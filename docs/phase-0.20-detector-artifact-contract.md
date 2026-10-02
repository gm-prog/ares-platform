# ARES Phase 0.20 — Detector Artifact Contract and Safe Runtime Loader

**Status:** contract and loader implemented. **No model is trained, no weights are promoted, and the
runtime detector remains not ready.** The experimental `2 → 4 → 1 → 4 → 2` autoencoder is *not*
reconciled with the runtime `2 → 8 → 2 → 8 → 2` model and cannot be served.

Phase 0.20 adds the missing boundary between research/evaluation artifacts and the runtime anomaly
service: a strict, versioned manifest plus a fail-closed loader that a future, explicitly approved
artifact must pass before the detector may serve inference.

## What is frozen

| Contract element | Value |
| --- | --- |
| Detector features (`FEATURE_ORDER`) | `["avg_latency_ms", "error_rate_pct"]` |
| Runtime architecture | `[2, 8, 2, 8, 2]` (input 2, hidden 8, latent 2, hidden 8, output 2) |
| Model type | `metric_autoencoder` |
| Threshold policy | dynamic baseline: `mean + 3.0 × population_stdev` over at most 1000 observations, warm-up 50 observations, fallback `0.5`, baseline updated only by sub-threshold observations |
| Manifest format version | `1` |

The threshold rule is declared in the manifest so an artifact cannot silently arrive with a
different threshold policy; it must match the runtime policy exactly. The runtime's dynamic baseline
logic itself is unchanged.

## Artifact layout

An artifact is two files in the same directory:

```text
manifest.json   versioned contract metadata (JSON)
weights.pt      torch.save() of a raw OrderedDict[str, Tensor] state dict
```

The manifest contains at minimum:

| Field | Meaning |
| --- | --- |
| `format_version` | Manifest contract version; must be `1` |
| `artifact_id` | Stable identifier for this artifact |
| `model_type` | Must be `metric_autoencoder` |
| `architecture` | Must be `[2, 8, 2, 8, 2]` |
| `feature_order` | Must equal the frozen feature order exactly |
| `normalization` | Produced by `DetectorNormalization.to_dict()`; parsed by `from_dict()` |
| `threshold_rule` | Must equal the runtime threshold policy, including warm-up 50, fallback `0.5`, `mean + 3.0 × population_stdev`, sub-threshold-only updates, and `max_observations=1000` |
| `promotion_status` | `draft`, `candidate`, `approved`, or `rejected` |
| `training_provenance` | Non-empty object with `source` and a timezone-aware `created_utc` |
| `weights_sha256` | Lowercase SHA-256 hex digest of the weights file bytes |
| `weights_file` (optional) | Plain filename next to the manifest; not a path |

Normalization reuses the existing `DetectorNormalization` serializer — there is no second
normalization format. Unknown manifest keys are rejected rather than ignored.

## Validation order

`load_detector_artifact()` applies these checks in order and raises an `ArtifactError` subclass on
the first failure. It never falls back to a partially matching model and never returns a model it
has not fully validated.

1. manifest file exists and parses as a JSON object — `ArtifactManifestError`
2. manifest schema, required/unknown keys, and `format_version` — `ArtifactManifestError`
3. `feature_order` equals the frozen runtime order — `ArtifactCompatibilityError`
4. `architecture` equals the runtime architecture — `ArtifactCompatibilityError`
5. `normalization` reuses `DetectorNormalization.from_dict()` — `ArtifactCompatibilityError`
6. `threshold_rule` equals the runtime threshold policy — `ArtifactCompatibilityError`
7. `training_provenance` is present and well formed — `ArtifactManifestError`
8. `promotion_status` is explicitly `approved` — `ArtifactPromotionError`. Checked **before** any
   weights bytes are read, so an unapproved artifact is rejected without touching its weights.
9. weights file exists and its SHA-256 matches the manifest — `ArtifactIntegrityError`
10. the payload is a raw state dict of finite tensors and loads into the runtime model with
    `strict=True` — `ArtifactIntegrityError` / `ArtifactCompatibilityError`

`torch.load(..., weights_only=True)` is used so a weights file cannot execute arbitrary code.

## Runtime behavior

- `AnomalyDetector.load_artifact(manifest_path=..., weights_path=...)` is the **only** way weights
  are adopted, and the manifest path is always explicit. Nothing auto-loads, and no environment
  variable or default path is consulted.
- Any validation failure leaves the detector **not ready** (`is_ready == False`,
  `normalization is None`, `artifact_manifest is None`) and re-raises. If a previously loaded
  artifact is replaced by a failing load, the stale model is discarded rather than kept serving
  (fail closed).
- A successful load resets the process-local baseline, because reconstruction losses from a
  different model are not comparable.
- Today, with no approved artifact configured, behavior is unchanged:
  `is_ready == False` and `POST /api/v1/detect` returns `503 detector_not_ready`.
- `GET /api/v1/detector/status` is a read-only addition exposing readiness and safe artifact
  metadata (`artifact_id`, `format_version`, `model_type`, `architecture`, `feature_order`,
  `promotion_status`, `weights_sha256`). It never returns filesystem paths or provenance payloads.

```json
{"ready": false, "artifact": null}
```

## Validation CLI

```bash
python scripts/validate_detector_artifact.py --manifest path/to/manifest.json
python scripts/validate_detector_artifact.py --manifest manifest.json --weights weights.pt
python scripts/validate_detector_artifact.py --manifest manifest.json --allow-unapproved
```

Exit codes: `0` valid (and approved, unless `--allow-unapproved` is given), `1` validation failure,
`2` the manifest could not be read at all. Failures print a JSON report with a `category` of
`malformed_manifest`, `incompatible_artifact`, `integrity_failure`, `unapproved_artifact`, or
`missing_file`. `--allow-unapproved` inspects a draft/candidate artifact's compatibility for
review; it does **not** make the artifact loadable by the runtime.

## Producing a future artifact

Outside this phase: train and validate a candidate, export the runtime architecture
(`2 → 8 → 2 → 8 → 2`) as a raw state dict, compute its SHA-256, and write the manifest with
`promotion_status` still `draft`. Validate with the CLI, review the evidence, and only then set
`promotion_status` to `approved`. Commit no weights to this repository; artifacts are deployment
inputs, not source.

## What this phase does not do

- It does not decide whether the autoencoder is a good detector.
- It does not train, retrain, or promote any model; no weights file is created or committed.
- It does not reconcile the experimental `2 → 4 → 1 → 4 → 2` model with the runtime architecture. A
  manifest declaring that architecture is rejected as incompatible.
- It does not change `FEATURE_ORDER`, threshold behavior, dynamic baseline logic, the scheduler, the
  payment service, or the telemetry schema.
