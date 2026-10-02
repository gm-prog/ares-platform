# Phase 0.21 — Runtime-Compatible Detector Training Pipeline

Phase 0.11–0.18 trained and evaluated the historical **experimental** autoencoder
`2 → 4 → 1 → 4 → 2` and concluded that it had not demonstrated a reproducible
advantage over the trivial mean-vector baseline. Phase 0.21 asks the narrow
follow-up question:

> Does a freshly trained autoencoder using the **actual runtime architecture**
> (`2 → 8 → 2 → 8 → 2`, i.e. `MetricAutoencoder(input_dim=2, latent_dim=2)`)
> show any measurable advantage over the existing mean-vector baseline on
> source/run-held-out normal evaluation, plus evaluation-only degraded and
> recovery windows reused across folds?

Any outcome — useful, not useful, or inconclusive — is an acceptable result of
this phase. The pipeline exists to produce auditable evidence, not to reach a
particular conclusion.

## Headline result

> The runtime-compatible training pipeline produced an auditable **draft**
> artifact, but the experiment did **not** demonstrate a detector-quality
> advantage over the established mean-vector baseline.

Read in this order:

1. **Runtime-policy result.** Under the frozen runtime threshold policy the
   autoencoder flagged far fewer held-out normal windows than the baseline
   (3/112 vs 112/112) and far fewer recovery windows (31/672 vs 672/672), with
   both methods at 672/672 on degraded windows. These numbers are reported as
   raw measurements only.
2. **Score-scale interaction — why that is not a win.** The runtime policy
   starts every stream at the 0.5 fallback threshold and only accepts
   sub-threshold observations into its baseline. The mean-vector baseline's
   scores on normalized normal windows are of order 1–8, i.e. far above the
   fallback, so its baseline never accumulates and its threshold stays **pinned
   at the fallback in 14/14 folds**; the autoencoder's much smaller scores adapt.
   The runtime-policy view is therefore labeled
   `not_comparable_due_to_score_scale` and
   `invalid_for_model_quality_comparison`: it measures the interaction between
   each score distribution and the frozen threshold state machine, and it is
   **not evidence of better anomaly detection** by the autoencoder.
3. **Comparable result (Phase 0.13 rule).** Scoring each method against
   `mean + 3 × population SD` of *its own* training reconstruction errors — the
   rule used by the earlier phases — the autoencoder flagged **14/112** held-out
   normal windows vs **10/112** for the baseline, and **87/672** recovery
   windows vs **30/672**. The verdict is `inconclusive`, leaning against the
   autoencoder; the model-quality conclusion is **no demonstrated advantage**.
4. **Degraded saturation.** Both methods flagged **672/672** degraded row
   evaluations under both rules, so degraded detection cannot separate the
   methods. This is saturation of the evaluation, not shared model quality.
5. **Recovery behavior.** Recovery windows inflate the autoencoder's flag rate
   under the comparable rule; 13 of its runtime-policy recovery flags fell
   outside its training feature range, consistent with a distribution shift
   rather than a measured service fault.
6. **Workload confounding.** Normal, degraded, and recovery windows were
   collected in different source/runs at different achieved request rates
   (LOW/MEDIUM/HIGH bands), so phase differences co-vary with workload context
   here. Request rate is diagnostic context only: it is not a detector feature
   and it does not influence normalization, weights, or thresholds.

The draft artifact is stored at `data/telemetry/training/phase-0.21/artifact/`
(weights SHA-256 `6c7c7f8e…`, `promotion_status = "draft"`), the runtime still
returns `503 detector_not_ready`, and the full numeric record is in
`data/telemetry/training/phase-0.21/runtime-detector-evaluation.{json,md}`.

**Repetition qualifier.** The 14 folds score the *same* 48 degraded and 48
recovery windows, so aggregate counts such as `48 × 14 = 672` are repeated,
nested row evaluations — not 672 independent experiments. Source/run is the
analysis unit.

## Corrective pass (Phase 0.21.1)

A corrective pass hardened this phase's evidence semantics, provenance, tests,
and wording. It did **not** retrain anything and did **not** change the frozen
training configuration (500 epochs, batch size 32, learning rate 0.01, seed 42).

* The runtime-policy comparison is now formally `not_comparable_due_to_score_scale`
  / `invalid_for_model_quality_comparison`; the only model-quality verdict is
  derived from the comparable Phase 0.13 per-method rule.
* Commit provenance now distinguishes `training_execution_commit`,
  `working_tree_dirty`, and `artifact_source_commit` (kept `null`; no future SHA
  is ever inferred).
* Evidence wording and rendering were rewritten so the policy/score-scale
  interaction cannot be read as detector superiority.

**Evidence availability: the original raw evidence is not in Git.** The original
Phase 0.21 generated JSON/Markdown evidence is not present in the Git tree, and
this corrective phase does not regenerate or reconstruct the raw experiment. The
underlying telemetry corpus was lost during a sandbox rollback (the sandbox
returned to a pre-Phase-0.21 commit and `data/telemetry/` — which is Git-ignored
— was empty), so no re-run was possible without collecting a new corpus, which
this task deliberately did not do. The documented measurements below are retained
as **historical summary evidence** from the original execution; they are not raw
evidence, and this document does not claim that the repository contains the raw
evidence. Re-running the documented command against an equivalent corpus
regenerates both the measurements and the corrected rendering. Each generated
run records its own `code_provenance` block, including the commit checked out at
execution time, rather than asserting the final implementation commit.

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
  Degraded and recovery rows do not participate in normalization fitting, weight
  training, or threshold selection; during runtime-policy replay they are passed
  through the frozen state machine as evaluation observations.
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

Degraded and recovery rows are loaded for evaluation only. They do not
participate in normalization fitting, weight training, or threshold selection,
and no checkpoint is chosen from them; the test suite asserts the training part
of this by training twice — with and without the evaluation phases present — and
requiring byte-identical weights. During runtime-policy replay they are passed
through the frozen state machine as evaluation observations, so the
process-local runtime baseline can evolve under the real runtime update rule
while they are scored. That is scoring behavior, not fitting: no artifact,
normalization value, or threshold is selected from those rows.

## Evaluation design

The pipeline reuses the Phase 0.12/0.13/0.18 methodology:

* rows are grouped by recorded source path and ordered by earliest normal
  timestamp (`group_source_runs`);
* expanding walk-forward folds hold out one **whole later** source/run as
  validation while all strictly earlier groups train (`walk_forward_folds`); a
  source/run is never split between training and validation, and rows are never
  shuffled across runs. **This source-held-out treatment applies to normal data
  only**: degraded and recovery windows are evaluation-only rows reused in every
  fold, so fold results for those phases are correlated by construction;
* each fold trains its own model and fits its own `DetectorNormalization` from
  its training rows only;
* two comparison views are reported, and they are **not** interchangeable:
  * **Offline comparability rule** (Phase 0.13/0.18): each method's threshold is
    `mean + 3 × population SD` of *that method's own* training reconstruction
    errors, so the autoencoder and the mean-vector baseline are scored on equal
    terms;
  * **Runtime policy (measurements only)**: the autoencoder is replayed through
    the real `AnomalyDetector.detect` with the shipped warm-up/fallback/
    multiplier rule, and the mean-vector baseline is replayed through an
    identical state machine (equivalence is asserted against the detector in
    the test suite). These results are preserved for auditability but are
    reported as `not_comparable_due_to_score_scale` /
    `invalid_for_model_quality_comparison` and are never used as a
    model-quality verdict, because each score distribution interacts
    differently with the frozen fallback threshold.
* results are reported per fold and per source/run — reconstruction-loss
  distributions, threshold crossings, normal false positives, degraded
  detections, and recovery behaviour — never collapsed into one accuracy number.

The Phase 0.13 advantage rule applies unchanged **to the comparable per-method
rule only**: an autoencoder advantage is called repeated only when it improves
the observed trade-off in at least two folds without increasing normal false
positives in any fold; otherwise the report says no advantage was demonstrated.
It is deliberately **not** applied to the runtime-policy view.

## Determinism and provenance

Training is deterministic for a fixed corpus, seed, and configuration in this
environment: one CPU thread, seeded initialization, and a seeded per-epoch
shuffle. Bit-for-bit identity across different PyTorch builds is **not**
claimed. Each run records the seed, epochs, batch size, learning rate,
optimizer/loss, training sample and source counts, source/run identities, the
training timestamp, the corpus SHA-256, commit provenance, the final training
loss, and the per-fold validation loss.

Commit provenance is deliberately explicit about what is and is not known:

```text
code_commit                    commit recorded with the evidence
training_execution_commit      commit checked out when the pipeline ran
working_tree_dirty             true/false/null from `git status --porcelain`
artifact_source_commit         null unless a later commit is explicitly recorded
```

The pipeline cannot know the SHA of a commit that does not exist yet, so
`artifact_source_commit` stays `null` and no future commit is ever inserted
retroactively. `training_execution_commit` is a statement about the execution
environment only; it is **not** a claim that training ran from the final commit
of the implementation.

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
artifact identifier, its weights SHA-256, the promotion status, commit
provenance, and an explicit `evidence_availability` block stating where the
generated evidence was written and that it is not tracked by Git.

Language in the report stays descriptive (`observed`, `measured`, `consistent
with`, `not demonstrated`, `inconclusive`). Source/run is the analysis unit and
windows are nested observations: degraded and recovery rows repeat across folds
and are not independent samples. Workload bands are context only. A draft
artifact is not a production-approved detector, and this phase deliberately
does not build promotion or deployment tooling.

## Evidence availability

* Raw Phase 0.21 evidence (the JSON/Markdown produced by a run) is written to
  the local, Git-ignored paths given on the command line
  (`data/telemetry/training/phase-0.21/` by default). It is **not tracked by
  Git**, and the repository does not claim to contain the original raw evidence.
* The original Phase 0.21 raw evidence is **absent** from the Git tree. The
  telemetry corpus that produced it was lost in a sandbox rollback, so this
  corrective phase neither regenerated nor reconstructed it.
* The measurements quoted in this document are retained as a **historical
  summary** from the original execution. A summary is not a substitute for raw
  evidence; treat these numbers as reported results, not as an artifact this
  repository can currently re-derive.
* Re-running the documented command against an equivalent corpus regenerates the
  evidence with the corrected rendering and records its own `code_provenance`,
  including the commit checked out at execution time.

## Limitations

Source/run is the analysis unit and windows are nested observations. Only normal
data is source/run-held-out; degraded and recovery windows are evaluation-only
rows reused across folds and are not independent samples. Workload bands are
context, not detector inputs. A draft artifact is not a production-approved
detector.
