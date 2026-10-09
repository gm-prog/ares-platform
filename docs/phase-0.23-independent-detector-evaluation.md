# Phase 0.23 — Independent Detector Evaluation & Candidate Comparison

Phase 0.23 builds the evaluation boundary ARES was still missing. Phase 0.20
froze the detector contract, Phase 0.21 trained a runtime-compatible candidate
and compared it against the established mean-vector baseline inside a
*train-and-evaluate* pipeline, and Phase 0.22 made the identity of the data used
for such a run independently verifiable. None of that answered the phase's
scientific question about an **existing** artifact:

> Does a specified candidate detector demonstrate a defensible detection-quality
> advantage over the established baseline under an independent, leakage-resistant
> evaluation protocol?

The answer is not assumed to be yes. A no-superiority result is a valid and
expected outcome, and the evaluator is built so that it cannot report anything
stronger than the evidence supports.

Phase 0.23 is an evaluation/evidence phase only:

* it is **not** a production-serving phase;
* it is **not** a model-serving integration phase;
* it is **not** an artifact-promotion phase;
* it does not retrain, redesign, or re-threshold the detector.

> **Phase 0.23 does not constitute production readiness or automatic detector
> promotion.**

## 1. The scientific question

The evaluator answers one question, in machine-readable form:

```text
superiority_demonstrated | no_demonstrated_advantage | inconclusive | invalid_evaluation
```

Everything else in the evidence exists to make that verdict auditable: which
artifact bytes were scored, which dataset bytes were scored, whether the two are
independent, where the thresholds came from, and which measurements are *not*
allowed to support a conclusion.

## 2. Evaluator inputs

`scripts/evaluate_detector_candidate.py` consumes only explicit inputs:

| Input | Meaning |
| --- | --- |
| `--artifact-manifest` | the explicit candidate artifact manifest; required |
| `--weights` | optional explicit weights path (defaults to the manifest's `weights_file`) |
| `--dataset-manifest` | Phase 0.22 manifest of the **independent evaluation** dataset |
| `--calibration-manifest` | Phase 0.22 manifest of the **calibration** dataset |
| `--dataset-base-dir` | directory the manifests' portable paths resolve against |
| `--evidence-dir` | where the JSON and Markdown evidence are written |
| `--code-commit` | execution commit; omitted means Git discovery, an explicit value is preserved |

There is no default artifact path, no "latest" lookup, no model discovery, and
no silent fallback artifact. The candidate must be named explicitly. The
evaluation dataset is not taken from the command line as loose files: it is
resolved from the manifest's recorded source files after verification, so the
set of scored bytes is the set the manifest identified.

Three roles are kept apart and are never interchangeable:

* **candidate fitting** — what influenced the artifact's weights and
  normalization. It is already fixed when the evaluator runs, and it is recorded
  by the artifact itself.
* **calibration** — an explicitly supplied dataset that fits the mean-vector
  baseline and derives each method's comparable threshold. It must be disjoint
  from the evaluation dataset.
* **evaluation** — the verified, independent dataset whose observations are
  scored. It never influences normalization, weights, thresholds, or any choice.

## 3. Artifact identity

The evaluator validates the artifact with the frozen Phase 0.20 loader
(`load_detector_artifact`, `require_approved=False`) before scoring anything:
format version, model type, architecture, feature order, normalization,
threshold rule, weights existence, weights SHA-256, and strict state-dict load.
The report records:

```text
artifact_id, format_version, model_type, architecture, feature_order,
promotion_status, weights_sha256, weights_file, weights_path,
manifest_sha256, normalization, threshold_rule, training_provenance,
artifact_training_execution_commit, artifact_source_commit,
evaluation_execution_commit, approved_only_validation
```

Plus explicit integrity flags: `integrity_verified`,
`weights_file_present`, `state_dict_loaded_strictly`,
`weights_sha256_matches_manifest`.

Evaluation of a **draft** artifact is allowed because this is an evaluation
workflow, but the report always names its `promotion_status`, and an
`approved_only_validation` probe records that the artifact was not silently
treated as approved. The evaluation is read-only: the artifact directory is
never written to, the weights are never modified, and no status transition
(`draft → candidate`, `draft → approved`, `candidate → approved`) exists in this
code path — the repository contains no promotion function at all.

The evidence answers "exactly which bytes of which artifact were evaluated?"
with the artifact id, the artifact manifest SHA-256, and the weights SHA-256.

## 4. Dataset identity

Both datasets use the Phase 0.22 infrastructure and nothing else:
`load_manifest` → `verify_manifest` → resolve recorded inputs → only then load
observations. There is no second dataset-identity mechanism and no duplicated
manifest hashing.

The order is strict and fail-closed:

```text
manifest load -> manifest validation -> dataset verification
    -> evaluation dataset resolution -> load rows -> score
```

A verification failure (missing, added, changed, or drifted input, unreadable
data, unsupported manifest) raises a data error and **no evidence is written**:
a successful-looking report can never claim verified data that did not verify.

The report records, for both the evaluation and calibration datasets:
`manifest_format_version`, `manifest_sha256`, `dataset_id`, `corpus_sha256`,
`hash_algorithm`, `canonicalization`, `feature_order`, `input_file_count`,
per-file inventory (`source`, `row_kind`, `sha256`, `size_bytes`, `row_count`,
`phase_counts`, `source_runs`), the dataset-level `source_runs`, and the full
verification block (`verified`, `checked_file_count`, `expected_file_count`,
`mismatch_count`, `mismatches`).

## 5. Training / evaluation separation

Independence is the central requirement, and it is checked, not assumed:

```text
training source/run set ∩ evaluation source/run set = empty
```

* The **training set** is the artifact's recorded
  `training_provenance.training_sources`. It is never inferred.
* The **evaluation set** is the union of the manifest's recorded source files
  and their recorded `source_runs`.
* The **calibration set** is the calibration manifest's recorded sources; it too
  must be disjoint from the evaluation dataset.

### Recorded training-source provenance must be structurally valid

Independence is only as trustworthy as the provenance it is derived from, so the
recorded list is validated **before** it can yield identities. Provenance is
usable only when it is:

* **present** — a missing `training_sources` field means the provenance is
  unavailable, which is not the same as an empty-but-valid list;
* a **JSON array** — never a bare string, number, object, boolean, or null. A
  bare string in particular is rejected rather than iterated into character
  identities, and a non-iterable value is rejected rather than raising;
* **non-empty**; and
* composed **entirely of strings** that are non-empty after stripping, free of
  control characters, and carry a usable file-name component.

Values are never coerced, and one bad element invalidates the whole list: a
partially valid list fails closed rather than being silently trimmed, because a
dropped entry could hide a real training source. Every rejection yields
`invalid_evaluation` with `independence.status = unestablished`, an explicit
`category` in the evidence
(`training_sources_missing`, `training_sources_empty`,
`training_sources_not_a_list`, or `training_sources_invalid_elements`, with
per-element reasons where applicable), and **no observation is loaded or
scored** — the independence boundary is settled before any evaluation
observation is loaded for scoring (manifest verification has already confirmed
file identity, which is what makes the recorded sources trustworthy). The
no-loading guarantee is regression-tested by replacing the row loaders with
failures. Only `training_sources_valid` provenance can establish independence.

### Source/run semantics under the Phase 0.22 convention

Under the current Phase 0.22 convention a **telemetry** manifest records the
portable source-file path as its `source_runs` identity, so for telemetry the
source-file identity and the source/run identity coincide. A prepared
**candidate** manifest instead records the candidate file as `source` and the
originating telemetry files as `source_runs`. The evaluator therefore compares
identities using the union of **recorded source files *and* recorded
source/run identities** on both sides: evaluation and calibration each use this
symmetric identity set. A training source that appears only as a run label, or
a calibration lineage recorded only in `source_runs`, cannot slip past the
check.

### Identity comparison

Identities are compared after canonicalisation (absolute resolved path,
base-relative portable path, and the recorded value) so a manifest that records
portable paths and provenance that records absolute paths still match. A
basename-only match is treated as an **ambiguous identity** and invalidates the
evaluation rather than being ignored: failing closed is preferred to a silent
overlap.

The report exposes both identity lists, the overlap entries with the keys they
matched on, the ambiguous matches, the counts (training sources, evaluation
sources, evaluation source/runs, calibration sources, calibration source/runs,
and each overlap count), the disjointness booleans, and the resulting status:
`established`, `violated`, or `unestablished`.

When independence fails, the evaluator **does not load or score any
observation**. It writes an explicitly invalid record (no comparison blocks are
computed) and exits non-zero, so the refusal is auditable and no incomparable
number can be read out of it.

> **Training-source independence is verified against the artifact's recorded
> provenance.** This evaluator does not independently reconstruct or
> cryptographically prove which dataset was historically used to train the
> artifact. It can establish that the artifact *says* its training sources are
> `X`, that the evaluation manifest records sources `Y`, and that `X ∩ Y` is
> empty; it cannot independently prove that the weights were produced from
> exactly `X`. Recorded provenance is auditable evidence, not proof, and the
> evidence output states this limitation explicitly.

## 6. No retraining

The evaluator never calls a training function. It imports the training module
only for its pure helpers (`load_normal_rows`, `load_phase_rows`,
`runtime_errors`, `mean_baseline_errors`, `training_threshold`, `distribution`,
`replay_autoencoder`, `replay_baseline`, `workload_context`) and calls them
module-qualified. A regression test replaces `train_runtime_autoencoder`,
`evaluate_fold`, `run_pipeline`, `write_draft_artifact`, and the historical
`train_autoencoder` with failures and the evaluation still succeeds.

The report records the artifact's own training execution commit and the
evaluator's execution commit separately, and never invents an
`artifact_source_commit`.

## 7. Baseline definition

The comparison baseline is the established mean-vector baseline, unchanged: the
mean vector of the calibration normal rows in the artifact's normalized feature
space, scored as the mean squared per-feature deviation
(`scripts.run_anomaly_experiment.mean_baseline_errors`) — the same definition
Phase 0.21 used against each fold's training vectors. It is not replaced, and it
is not adjusted to improve the candidate's result.

The comparable view scores **both** methods over the *same* normalized
evaluation vectors, so the two score distributions live in one space. A
regression test pins this: a zeroed candidate reconstructs the origin, and the
baseline's comparable scores must land in the same O(1) range rather than the
raw-feature range the runtime-policy replay helper uses.

## 8. Model-quality methodology (comparable view)

`model_quality_comparison` reuses the Phase 0.13/0.18/0.21 rule form with the
calibration set playing the role of the per-method fitting data:

```text
threshold(method) = mean + 3 x population SD of that method's own
                    calibration reconstruction errors
flag(observation) = score > threshold(method)
```

* candidate calibration errors: `runtime_errors(model, calibration_vectors)`
* baseline calibration errors: `mean_baseline_errors(calibration_vectors,
  calibration_vectors)`
* both thresholds are fixed constants for the whole evaluation run

**Threshold provenance** is explicit in the evidence: the rule, the calibration
`dataset_id`, its manifest SHA-256, its sources and row count, the disjointness
flag, and each method's threshold with its calibration error distribution. No
evaluation observation influences a threshold; there is no threshold search, no
tuning, and no selection. A regression test proves the thresholds are identical
for two different evaluation datasets evaluated against the same calibration
set.

Only this view can support the verdict. Reporting per stream:

| Stream | Reported |
| --- | --- |
| normal | `false_positives`, `false_positive_rate`, total observations, source/run count, per-source results, score distribution |
| degraded | `detections`, `detection_rate`, `false_negatives`, total, source/run count, per-source results, score distribution |
| recovery | `detections`, `detection_rate`, `missed`, total, source/run count, per-source results, score distribution |

## 9. Runtime-policy methodology (separate view)

`runtime_policy_replay` replays each evaluation stream in time order from a
**cold** state through the frozen Phase 0.20 threshold state machine: the real
`AnomalyDetector` for the candidate and the equivalent policy state machine for
the baseline (warm-up 50 observations, fallback 0.5,
`mean + 3.0 x population SD`, sub-threshold-only baseline updates, at most 1000
baseline observations). Cold start means the fallback threshold applies during
warm-up exactly as it would for a freshly started detector.

This view is operational measurement only and is labeled
`invalid_for_model_quality_comparison` / `not_comparable_due_to_score_scale`
with `is_superiority_evidence: false`, reusing the Phase 0.21 reason. The
baseline's policy replay scores raw feature values against the normalized mean,
so its scores sit far above the fallback and its threshold stays pinned; any
difference therefore measures a policy/score-scale interaction, not detection
quality.

The two views are never collapsed into one headline metric, and the verdict
records `runtime_policy_used_for_verdict: false`.

## 10. Verdict logic

```text
invalid_evaluation
    independence not established (unrecorded training sources, overlap, or an
    ambiguous identity match)

inconclusive
    independent normal source/runs < 3, or no degraded observations, or no
    recovery observations, or mixed source-level results, or source-level
    results favour the candidate while aggregate normal false positives rose

no_demonstrated_advantage
    no evaluation source improved and none regressed under the comparable rule

superiority_demonstrated
    >= 2 source/runs improved under the Phase 0.13 trade-off rule
    with 0 regressed source/runs and no aggregate normal false-positive increase
```

The source/run is the analysis unit. A source *improves* when the candidate
flags more degraded observations without flagging more normals, or matches
degraded recall with strictly fewer normal false positives; it *regresses* when
it flags more normals, or flags fewer degraded or recovery observations without
a compensating normal improvement. Regressions take precedence within a source,
so a source that improves one dimension while regressing another can never count
as an improvement. A candidate is never declared superior merely because one
aggregate metric improved, reconstruction loss became smaller, degraded
detection was saturated, a fallback threshold happened to favour it, the
independent data was thin, or one source improved while another regressed.

No statistical test is implemented, so no significance, confidence interval, or
power claim is made; the verdict is a conservative decision rule, and the
evidence records `statistical_significance_claimed: false`.

## 11. Evidence outputs

**Machine-readable** (`detector-evaluation.json`): `evaluation_format_version`,
`evaluation_id` (deterministic over artifact id, artifact manifest SHA-256,
weights SHA-256, evaluation `dataset_id`/manifest SHA-256, calibration
`dataset_id`/manifest SHA-256), `phase`, `objective`, `code_commit`,
`code_provenance`, `generated_utc`, `dataset_base_dir`, `configuration`
(feature order, runtime architecture, threshold rule, both methodologies, the
source trade-off rule, the independence rule, the minimum source count, the
analysis unit, and the evaluated artifact's promotion status), `artifact`,
`dataset`, `calibration_dataset`, `independence`, `model_quality_comparison`
(rule, threshold provenance, streams, source trade-off), `runtime_policy_replay`,
`per_source_results`, `coverage`, `evaluation_repetition`, `workload_context`,
`verdict` (verdict, `is_superiority_evidence`, basis, rule, checks, reasons,
statement), `limitations`, and `evidence_availability`.

**Human-readable** (`detector-evaluation.md`): Conclusion, Evaluation identity,
Artifact identity, Dataset identity, Independence / leakage checks (with the
identity lists), Methodology, Normal results, Degraded results, Recovery
results, Baseline comparison (per-source table), Runtime-policy replay, Verdict,
Limitations, Repetition, and Workload context. The conclusion opens with the
verdict and states that the evaluation does not constitute production readiness
or automatic detector promotion, so it cannot be misread as certification.

## 12. Failure contract

| Situation | Behaviour |
| --- | --- |
| artifact missing / malformed / incompatible / wrong format version | data error, exit 2, nothing written |
| weights missing, unreadable, or SHA-256 mismatch | data error, exit 2, nothing written |
| dataset or calibration manifest missing/malformed/unsupported | data error, exit 2, nothing written |
| dataset verification mismatch (missing/added/changed/drifted input) | data error, exit 2, nothing written |
| calibration source without normal observations | data error, exit 2, nothing written |
| training-source provenance missing, empty, of the wrong type, or containing unusable elements | no observations loaded or scored; an explicitly invalid record is written, exit 1 |
| independence violated or unestablished | no observations loaded or scored; an explicitly invalid record is written, exit 1 |
| normal run | evidence written, exit 0 (whatever the verdict) |

The evaluator never writes an approved artifact, never modifies the supplied
weights, never updates an artifact in place, never changes production runtime
configuration, and never readies or serves the detector.

## 13. Repetition and dependence

Each evaluation observation is scored once in the comparable view and once in
the runtime-policy view. The evidence states that
`row evaluation count != independent experiment count` and that the source/run
is the analysis unit; the number of independent evaluation sources is recorded
next to the row counts.

## 14. Workload context

Achieved request rate is reported per source/run as **context only**, with the
Phase 0.18 bands, and is labeled as never being a detector feature, never
entering a score, and never modifying a threshold. The evidence also notes that
fault/workload confounding is a data-collection property that is reported, not
corrected or fitted.

## 15. Limitations

* The evaluation measures detection behaviour on the supplied held-out dataset
  only; it is not a production-readiness, latency, throughput, or
  operational-safety assessment.
* No statistical hypothesis test is implemented, so no significance,
  confidence interval, or power claim is made.
* The number of independent sources is the analysis unit; re-scoring the same
  rows under another view is repetition, not an independent experiment.
* A dataset manifest proves the identity and integrity of data available to the
  verifier; it cannot prove that data which no longer exists still exists.
* The comparable rule derives each method's threshold from its own calibration
  errors, so a method that fits its calibration set very tightly receives a very
  tight threshold and its comparable flags can be dominated by numerical noise
  rather than generalization quality. This is a property of the established
  rule; it is reported, not corrected.
* A repeated improvement on a small synthetic-scale dataset is not
  production-level evidence; the source/run count and dataset size bound what an
  evaluation can support.
* Training-source independence is verified against the artifact's recorded
  provenance; this evaluator does not independently reconstruct or
  cryptographically prove which dataset was historically used to train the
  artifact. A recorded training-source list is evidence, not proof.
* Evaluating a draft artifact does not approve, promote, serve, or deploy it;
  the runtime detector remains `503 detector_not_ready`.

## 16. What the result does NOT prove

A `superiority_demonstrated` verdict on this evaluation does **not** prove that
the candidate is production-ready, safe, or better in general. It records that,
on the supplied independent dataset, under the comparable Phase 0.13 rule, the
candidate's source-level trade-offs were repeated and free of measured
regression, with sufficient independent coverage. It says nothing about
workloads, traffic patterns, or fault modes outside the evaluated dataset, and
it does not authorize promotion: promotion remains a separate, explicit human
decision that this phase does not implement.

Conversely, `no_demonstrated_advantage` or `inconclusive` does not prove that the
candidate is worse; it records that this evaluation did not demonstrate an
advantage.

## 17. Example commands

```bash
# 1. Record the identity of the calibration dataset and the held-out dataset.
python scripts/build_dataset_manifest.py \
    --input data/telemetry/phase-0.23/calibration \
    --output data/telemetry/phase-0.23/manifests/calibration.json
python scripts/build_dataset_manifest.py \
    --input data/telemetry/phase-0.23/holdout \
    --output data/telemetry/phase-0.23/manifests/holdout.json

# 2. Verify them (read-only, independent of the evaluator).
python scripts/verify_dataset_manifest.py \
    --manifest data/telemetry/phase-0.23/manifests/holdout.json

# 3. Evaluate an explicitly supplied candidate artifact.
python scripts/evaluate_detector_candidate.py \
    --artifact-manifest data/telemetry/training/phase-0.21/artifact/manifest.json \
    --dataset-manifest data/telemetry/phase-0.23/manifests/holdout.json \
    --calibration-manifest data/telemetry/phase-0.23/manifests/calibration.json \
    --dataset-base-dir . \
    --evidence-dir data/telemetry/training/phase-0.23
```

Exit codes: `0` evaluation completed, `1` evaluation invalid (record written),
`2` data/artifact problem (nothing written).

Evidence, datasets, and weights stay under the Git-ignored `data/telemetry/`
directory; no observations, manifests-with-observations, or model binaries are
tracked.

## 18. Regression coverage

`scripts/test_evaluate_detector_candidate.py` builds small deterministic
fixtures (no tracked telemetry, no committed weights) and covers artifact
identity, draft handling, dataset identity, dataset mutation, manifest mutation,
weight mutation, missing inputs, calibration validity, independence (disjoint,
overlapping, unrecorded, wrong-type, empty, partially valid, and ambiguous
cases), the provenance no-scoring proof, the no-retraining proof, the
score-space regression pin, candidate/baseline separation, per-source reporting,
threshold independence from evaluation data, runtime-policy separation, all four
verdict outcomes, single-source and mixed-result conservatism, promotion and
side-effect guarantees, provenance honesty, deterministic evaluation identity,
the JSON/Markdown evidence contracts, and the CLI exit codes.
