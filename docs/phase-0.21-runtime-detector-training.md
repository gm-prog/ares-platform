# Phase 0.21 — Runtime-Compatible Detector Training Pipeline

Phase 0.11–0.18 trained and evaluated the historical **experimental** autoencoder
`2 → 4 → 1 → 4 → 2` and concluded that it had not demonstrated a reproducible
advantage over the trivial mean-vector baseline. Phase 0.21 asks the narrow
follow-up question:

> Does a freshly trained autoencoder using the **actual runtime architecture**
> (`2 → 8 → 2 → 8 → 2`, i.e. `MetricAutoencoder(input_dim=2, latent_dim=2)`)
> show any measurable advantage over the existing mean-vector baseline on
> held-out, source-separated normal, degraded, and recovery data?

Any outcome — useful, not useful, or inconclusive — is an acceptable result of
this phase. The pipeline exists to produce auditable evidence, not to reach a
particular conclusion.

## Headline observed result (first run)

On the 120-window / 15-source normal corpus with 48 degraded and 48 recovery
windows (14 source-held-out folds), the trained runtime autoencoder did **not**
demonstrate an advantage over the mean-vector baseline:

* under the Phase 0.13 per-method training-error rule the autoencoder flagged
  *more* held-out normal windows than the baseline (14/112 vs 10/112) and more
  recovery windows (87/672 vs 30/672) — the comparison verdict is
  `inconclusive`, leaning against the autoencoder;
* degraded detection was saturated for both methods (672/672 in every fold), so
  that axis could not separate them;
* under the frozen runtime policy the autoencoder looked better on normal
  specificity (3/112 vs 112/112), but the baseline's threshold never left the
  0.5 fallback because its scores are of order 1–8, so that view measures the
  policy/score-scale interaction rather than detection quality.

The draft artifact is stored at `data/telemetry/training/phase-0.21/artifact/`
(weights SHA-256 `6c7c7f8e…`, `promotion_status = "draft"`), the runtime still
returns `503 detector_not_ready`, and the full numeric record is in
`data/telemetry/training/phase-0.21/runtime-detector-evaluation.{json,md}`.

## What this pipeline does not do

* It does not approve, promote, or deploy a model. The emitted artifact is
  **always** `promotion_status = "draft"`.
* It does not enable production inference. The runtime detector keeps returning
  `503 detector_not_ready` unless an operator explicitly configures an
  **approved** artifact through `AnomalyDetector.load_artifact`. There is no
  environment-variable, default-path, or startup auto-loading behaviour
  anywhere in this pipeline or the runtime.
* It does not commit binary weights. Weights are written only below an ignored
  output directory (by default `data/telemetry/training/phase-0.21/`), and the
  pipeline refuses output paths inside the tracked source tree.
* It does not tune the detection policy. Warm-up (50), fallback threshold
  (0.5), the multiplier (3.0), the population-standard-deviation statistic, the
  sub-threshold-only baseline update, and the 1000-observation baseline cap are
  exactly the shipped runtime rule and are declared verbatim in the manifest.
* It does not add detector features. Only the frozen features `avg_latency_ms`
  and `error_rate_pct` are used; request rate, CPU, packet loss, scheduler
  lateness, event-loop lag, concurrency, and fault configuration are never
  inputs.
* It does not run hyperparameter sweeps, ensembles, online learning, or extra
  ML frameworks — just `torch` with `MSELoss` and `Adam`, matching the runtime
  module.

## Data eligibility

Eligible training data is exactly the repository's existing normal-data
definition, reused rather than re-derived:

* raw telemetry JSONL rows are passed through `scripts/prepare_training_data.py`,
  which keeps only rows explicitly labelled `experiment_phase = "normal"`;
  degraded, recovery, and legacy unlabelled rows are excluded;
* prepared candidate files (`scripts/prepare_training_data.py --output …`) are
  accepted directly and their provenance is re-checked against the source rows.

Degraded and recovery rows are loaded for evaluation only. They never fit
normalization parameters, weights, or any threshold, and the test suite asserts
this by training twice — with and without the evaluation phases present — and
requiring byte-identical weights.

## Evaluation design

The pipeline reuses the Phase 0.12/0.13/0.18 methodology:

* rows are grouped by recorded source path and ordered by earliest normal
  timestamp (`group_source_runs`);
* expanding walk-forward folds hold out one **whole later** source/run as
  validation while all strictly earlier groups train (`walk_forward_folds`); a
  source/run is never split between training and validation, and rows are never
  shuffled across runs;
* each fold trains its own model and fits its own `DetectorNormalization` from
  its training rows only;
* two comparison views are reported:
  * **Offline comparability rule** (Phase 0.13/0.18): each method's threshold is
    `mean + 3 × population SD` of *that method's own* training reconstruction
    errors, so the autoencoder and the mean-vector baseline are scored on equal
    terms;
  * **Runtime policy**: the autoencoder is replayed through the real
    `AnomalyDetector.detect` with the shipped warm-up/fallback/multiplier rule,
    and the mean-vector baseline is replayed through an identical state machine
    (equivalence is asserted against the detector in the test suite).
* results are reported per fold and per source/run — reconstruction-loss
  distributions, threshold crossings, normal false positives, degraded
  detections, and recovery behaviour — never collapsed into one accuracy number.

The Phase 0.13 advantage rule applies unchanged: an autoencoder advantage is
called *repeated* only when it improves the observed trade-off in at least two
folds without increasing normal false positives in any fold; otherwise the
report says no advantage was demonstrated.

## Determinism and provenance

Training is deterministic for a fixed corpus, seed, and configuration in this
environment: one CPU thread, seeded initialization, and a seeded per-epoch
shuffle. Bit-for-bit identity across different PyTorch builds is **not**
claimed. Each run records the seed, epochs, batch size, learning rate,
optimizer/loss, training sample and source counts, source/run identities, the
training timestamp, the corpus SHA-256, the exact Git commit of the
implementation, the final training loss, and the per-fold validation loss.

The manifest uses the Phase 0.20 contract: `format_version = 1`,
`model_type = "metric_autoencoder"`, `architecture = [2, 8, 2, 8, 2]`,
`feature_order = ["avg_latency_ms", "error_rate_pct"]`, the exported
`DetectorNormalization.to_dict()`, the runtime threshold rule,
`promotion_status = "draft"`, `training_provenance`, `weights_file =
"weights.pt"`, and `weights_sha256 = SHA-256(weights.pt bytes)`.

## Reproducing

```bash
# 1. Eligible normal corpus (explicit normal rows only) plus evaluation phases.
python scripts/prepare_training_data.py \
    --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload \
    --output data/telemetry/training/phase-0.21/normal-candidate.jsonl

# 2. Train, evaluate, and emit the draft artifact (weights stay out of Git).
python scripts/train_runtime_detector.py \
    --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload/normal-*.jsonl \
    --output-dir data/telemetry/training/phase-0.21/artifact \
    --epochs 500 --batch-size 32 --learning-rate 0.01 --seed 42

# 3. Inspect the draft without approving it (exit 0), or confirm it is refused.
python scripts/validate_detector_artifact.py \
    --manifest data/telemetry/training/phase-0.21/artifact/manifest.json --allow-unapproved
python scripts/validate_detector_artifact.py \
    --manifest data/telemetry/training/phase-0.21/artifact/manifest.json   # unapproved_artifact
```

Exit codes from `train_runtime_detector.py`: `0` success, `1` training,
normalization, or artifact failure, `2` missing, invalid, or insufficient data.

## Evidence and interpretation

The run emits `runtime-detector-evaluation.json` and
`runtime-detector-evaluation.md` next to the artifact, covering the corpus
inventory, per-fold and per-source/run results for both methods under both
scoring rules, normalization parameters, training/validation losses, the
artifact identifier, its weights SHA-256, the promotion status, and the code
commit.

Language in the report stays descriptive (`observed`, `measured`, `consistent
with`, `not demonstrated`, `inconclusive`). Source/run is the analysis unit and
windows are nested observations: degraded and recovery rows repeat across folds
and are not independent samples. Workload bands are context only. A draft
artifact is not a production-approved detector, and this phase deliberately
does not build promotion or deployment tooling.
