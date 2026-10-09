"""Phase 0.23 - independent detector evaluation and candidate comparison.

Phase 0.21/0.22 trained a runtime-compatible candidate and made its data lineage
verifiable, but ARES still had no way to answer the phase's scientific question
with a separate evaluation boundary:

    Does a specified candidate detector demonstrate a defensible
    detection-quality advantage over the established mean-vector baseline under
    an independent, leakage-resistant evaluation protocol?

This module is an evaluation/evidence tool. It is **not** a serving path, it does
**not** promote anything, and it **never** trains: the model weights it scores
are exactly the bytes of the explicitly supplied candidate artifact.

Evaluation boundary
-------------------

Three roles are kept strictly apart, because they are not interchangeable:

* *candidate fitting* - what influenced the supplied artifact's weights and
  normalization (already fixed when this tool runs; recorded by the artifact);
* *calibration* - an explicitly supplied dataset, disjoint from the evaluation
  dataset, that fits the mean-vector baseline and derives each method's
  comparable threshold. No evaluation observation ever influences a threshold;
* *evaluation* - the verified, independent dataset whose observations are
  scored. It is never used for fitting, threshold selection, or weights.

Inputs are explicit and nothing is discovered implicitly: an artifact manifest
(plus optional explicit weights path), an evaluation dataset manifest, a
calibration dataset manifest, and a dataset base directory. There is no default
artifact path, no "latest" lookup, and no silent fallback artifact.

The independence invariant is machine-checkable and conservative:

    training source/run set ∩ evaluation source/run set = empty

When the artifact does not record its training sources, when the sets overlap,
or when a source identity can only be matched ambiguously, the evaluation is
recorded as ``invalid_evaluation`` and can never be reported as superiority.

Two evaluation views are reported and never collapsed into one headline metric:

* ``model_quality_comparison`` - the comparable Phase 0.13-compatible rule:
  each method's own calibration errors define its threshold
  (``mean + 3 x population SD``), and evaluation observations are flagged
  against that fixed threshold. Only this view can support a verdict.
* ``runtime_policy_replay`` - the observations replayed through the frozen Phase
  0.20 threshold state machine (real ``AnomalyDetector`` for the candidate, the
  equivalent policy machine for the baseline). It is preserved as operational
  measurement and labeled ``invalid_for_model_quality_comparison`` /
  ``not_comparable_due_to_score_scale``: it is not superiority evidence.

The verdict is derived from explicit, machine-readable rules and is
conservative: superiority requires repeated source-level improvement with no
source-level regression, sufficient independent source coverage, and no
independence or verification failure. A no-superiority result is a valid and
expected outcome.

Exit codes:

    0  evaluation completed (any verdict, including no demonstrated advantage)
    1  evaluation completed but is invalid (overlap/unestablished independence);
       an explicitly invalid record is written so the failure is auditable
    2  artifact, dataset, calibration, or configuration problem; nothing written

Usage:

    python scripts/evaluate_detector_candidate.py \\
        --artifact-manifest path/to/artifact/manifest.json \\
        --dataset-manifest data/telemetry/manifests/phase-0.23-holdout.json \\
        --calibration-manifest data/telemetry/manifests/phase-0.23-calibration.json \\
        --dataset-base-dir . \\
        --evidence-dir data/telemetry/training/phase-0.23
"""

from __future__ import annotations

import argparse
from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Sequence

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Module-qualified training import: the evaluation path calls only the pure
# scoring/loading helpers, and a test can prove no training function is reached
# by replacing the training entry points with failures.
from scripts import train_runtime_detector as training  # noqa: E402
from scripts.code_provenance import code_provenance, read_git_commit  # noqa: E402
from scripts.dataset_evidence import (  # noqa: E402
    DatasetEvidenceError,
    load_manifest,
    portable_path,
    resolve_portable,
    verify_manifest,
)
from services.anomaly_service.artifact import (  # noqa: E402
    ARTIFACT_FORMAT_VERSION,
    RUNTIME_ARCHITECTURE,
    RUNTIME_THRESHOLD_RULE,
    load_detector_artifact,
    sha256_file,
)
from services.anomaly_service.schemas import FEATURE_ORDER  # noqa: E402

# --- frozen evaluation contract ------------------------------------------------

EVALUATION_FORMAT_VERSION = 1

#: Evaluation streams; every stream is reported per source/run and in aggregate.
PHASES = ("normal", "degraded", "recovery")

#: Minimum independent evaluation sources required before superiority may be
#: claimed. It reuses the repository's whole-source evaluation convention
#: (``train_runtime_detector.MINIMUM_NORMAL_GROUPS``): a handful of rows is not
#: an independent experiment, so one or two sources cannot demonstrate anything.
MINIMUM_INDEPENDENT_SOURCES = training.MINIMUM_NORMAL_GROUPS

VERDICT_SUPERIORITY = "superiority_demonstrated"
VERDICT_NO_ADVANTAGE = "no_demonstrated_advantage"
VERDICT_INCONCLUSIVE = "inconclusive"
VERDICT_INVALID = "invalid_evaluation"

EXIT_OK = 0
EXIT_INVALID = 1
EXIT_DATA_ERROR = 2

#: Comparable model-quality rule; the Phase 0.13/0.18/0.21 rule form is reused
#: unchanged, with the explicitly supplied calibration set playing the role of
#: the per-method fitting data. No evaluation observation is ever involved.
MODEL_QUALITY_RULE = (
    "per-method calibration errors under the Phase 0.13-compatible rule: each "
    "method's threshold is mean + 3 x population SD of that method's own "
    "calibration reconstruction errors, and evaluation observations are flagged "
    "when their score exceeds their method's threshold. The calibration set is "
    "explicit, verified, disjoint from the evaluation dataset, and never "
    "contains evaluation observations."
)

RUNTIME_POLICY_RULE = (
    "Phase 0.20 frozen runtime policy replay: each evaluation stream is replayed "
    "in time order from a cold state through the real AnomalyDetector (candidate) "
    "and the equivalent policy state machine (mean-vector baseline): warm-up "
    f"50 observations, fallback {training.AnomalyDetector.FALLBACK_THRESHOLD}, "
    f"mean + {RUNTIME_THRESHOLD_RULE['multiplier']} x population SD, "
    "sub-threshold-only baseline updates, at most "
    f"{RUNTIME_THRESHOLD_RULE['max_observations']} baseline observations. This "
    "view is operational measurement only and is not a model-quality comparison."
)

INDEPENDENCE_RULE = (
    "source/run identity sets are compared after canonicalisation (absolute "
    "resolved path, base-relative portable path, and the recorded value). The "
    "evaluation is valid only when the artifact records a structurally valid, "
    "non-empty list of training source/run identities and the intersection with "
    "the evaluation dataset's recorded source and source/run identities is "
    "empty. A basename-only match is treated as an ambiguous identity and also "
    "invalidates the evaluation rather than being ignored. Malformed, missing, "
    "or empty training-source provenance cannot establish independence: it "
    "yields invalid_evaluation before any observation is loaded."
)

#: Honest scope of what the independence check can and cannot claim.
TRAINING_SOURCE_PROVENANCE_NOTE = (
    "Under the current Phase 0.22 convention a telemetry manifest records the "
    "portable source-file path as its source/run identity, so for telemetry the "
    "source-file identity and the source/run identity coincide; prepared "
    "candidate manifests additionally record the originating telemetry files as "
    "source_runs. Independence is verified against the artifact's *recorded* "
    "provenance: this evaluator does not independently reconstruct or "
    "cryptographically prove which dataset was historically used to train the "
    "artifact, so a recorded training-source list is auditable evidence rather "
    "than proof."
)

VERDICT_RULE = (
    "invalid_evaluation when independence cannot be established (unrecorded "
    "training sources, source/run overlap, or an ambiguous source match); "
    "otherwise inconclusive when independent source coverage is below "
    f"{MINIMUM_INDEPENDENT_SOURCES} normal sources, when degraded or recovery "
    "observations are absent, or when source-level results are mixed; otherwise "
    "no_demonstrated_advantage when no evaluation source improved and none "
    "regressed; otherwise superiority_demonstrated only when at least two "
    "sources improved under the Phase 0.13 trade-off rule with zero regressed "
    "sources and no aggregate normal false-positive increase. The runtime-policy "
    "view never contributes to the verdict, and a threshold is never tuned on "
    "the evaluation observations."
)

#: A single source/run trade-off, evaluated on the comparable view only. It is
#: the Phase 0.13 rule (``train_runtime_detector.TRADEOFF_RULE``) applied with
#: the source/run as the analysis unit; regressions take precedence so a source
#: that improves one dimension while regressing another can never count as an
#: improvement.
SOURCE_TRADEOFF_RULE = (
    "a source/run improves only when the candidate flags more degraded "
    "observations than the baseline without flagging more normals, or matches "
    "degraded recall with strictly fewer normal false positives; it regresses "
    "when the candidate flags more normal observations, or flags fewer degraded "
    "or recovery observations without a compensating normal improvement. "
    "Regressions take precedence over improvements within one source."
)

LIMITATIONS = (
    "The evaluation measures detection behaviour on the supplied held-out "
    "dataset only; it is not a production-readiness, latency, throughput, or "
    "operational-safety assessment.",
    "No statistical hypothesis test is implemented, so no significance, "
    "confidence interval, or power claim is made. The verdict is a conservative "
    "decision rule over whole source/runs, not an inferential statistic.",
    "The number of independent sources is the analysis unit: re-scoring the same "
    "rows under another view or fold is repetition, not an independent "
    "experiment.",
    "A dataset manifest proves the identity and integrity of data that is "
    "available to the verifier; it cannot prove that data which no longer exists "
    "still exists.",
    "Evaluation of a draft artifact is allowed for research purposes and does "
    "not approve, promote, serve, or deploy it; the runtime detector remains not "
    "ready.",
    "The comparable rule derives each method's threshold from its own calibration "
    "errors. A method that fits its calibration set very tightly therefore "
    "receives a very tight threshold, so comparable flags can be dominated by "
    "numerical noise instead of generalization quality; this is a property of "
    "the established rule and is reported rather than corrected.",
    "A repeated improvement on a small synthetic or synthetic-scale dataset is "
    "not production-level evidence; the source/run count and the dataset size "
    "bound what this evaluation can support.",
    "Training-source independence is verified against the artifact's recorded "
    "provenance; this evaluator does not independently reconstruct or "
    "cryptographically prove which dataset was historically used to train the "
    "artifact. A recorded training-source list is evidence, not proof.",
)


class EvaluationError(RuntimeError):
    """A configuration or evaluation problem that must not produce a report."""


def _data_error(message: str) -> Exception:
    return training.DataError(message)


def _portable_label(path: Path, base: Path) -> str:
    """Portable evidence label; falls back to the file name outside the base."""
    try:
        return portable_path(path, base)
    except DatasetEvidenceError:
        return Path(path).name


# --- training-source provenance validation -------------------------------------


def _type_name(value: Any) -> str:
    """JSON-shaped type name for evidence; never the value itself."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__  # pragma: no cover - defensive


def _identity_problem(text: str) -> str | None:
    """Why ``text`` cannot serve as a source/run identity, or None when it can."""
    if not text.strip():
        return "empty after stripping"
    if any(character < " " or character == "\x7f" for character in text):
        return "contains control characters"
    name = Path(text).name
    if not name or name in (".", ".."):
        return "has no file name component"
    return None


def _validate_training_sources(provenance: Mapping[str, Any]) -> dict[str, Any]:
    """Strictly validate the artifact's recorded training source identities.

    Independence is only as trustworthy as the provenance it is derived from, so
    the recorded list must be structurally valid *before* any identity comparison:

    * the field must be present (absent provenance is unavailable, not empty);
    * it must be a JSON array, never a bare string, number, object, or null — a
      string in particular must not be iterated into character identities;
    * it must be non-empty;
    * every element must be a string that is non-empty after stripping, free of
      control characters, and carries a usable file-name component.

    Values are never coerced, and a single bad element invalidates the whole
    list: a partially valid list fails closed rather than being silently
    trimmed, because a dropped entry could hide a real training source. The
    recorded strings are returned exactly as recorded (no rewriting).
    """
    result: dict[str, Any] = {
        "valid": False,
        "category": None,
        "detail": None,
        "recorded_value_type": None,
        "element_count": 0,
        "element_problems": [],
        "sources": [],
        "note": TRAINING_SOURCE_PROVENANCE_NOTE,
    }
    if "training_sources" not in provenance:
        result["category"] = "training_sources_missing"
        result["detail"] = (
            "the artifact records no training_sources field, so training-source "
            "provenance is unavailable"
        )
        return result
    raw = provenance["training_sources"]
    result["recorded_value_type"] = _type_name(raw)
    if not isinstance(raw, list):
        result["category"] = "training_sources_not_a_list"
        result["detail"] = (
            "training_sources must be a JSON array of source identity strings; "
            f"got {_type_name(raw)}"
        )
        return result
    result["element_count"] = len(raw)
    if not raw:
        result["category"] = "training_sources_empty"
        result["detail"] = (
            "the recorded training_sources array is empty, so no training "
            "source/run identity can be compared"
        )
        return result
    problems: list[dict[str, Any]] = []
    for index, item in enumerate(raw):
        if not isinstance(item, str):
            problems.append(
                {
                    "index": index,
                    "reason": f"expected a string, got {_type_name(item)}",
                }
            )
            continue
        reason = _identity_problem(item)
        if reason is not None:
            problems.append({"index": index, "reason": reason})
    if problems:
        result["category"] = "training_sources_invalid_elements"
        result["element_problems"] = problems
        result["detail"] = (
            f"{len(problems)} of {len(raw)} recorded training source element(s) "
            "are not usable source/run identities; the whole list is rejected "
            "rather than partially trusted"
        )
        return result
    result["valid"] = True
    result["category"] = "training_sources_valid"
    result["detail"] = (
        f"{len(raw)} recorded training source/run identit(ies) are structurally "
        "valid"
    )
    result["sources"] = list(raw)
    return result


# --- source identity -----------------------------------------------------------


def _identity_keys(value: str, base: Path) -> dict[str, str]:
    """Comparable keys for one recorded source identity.

    Every recorded form is kept because training provenance may record absolute
    paths while a manifest records portable ones; the caller must never miss an
    overlap merely because two records spell the same source differently.
    """
    text = str(value).strip()
    posix = Path(text).as_posix()
    keys = {"recorded": posix, "name": Path(posix).name}
    candidate = Path(text)
    if not candidate.is_absolute():
        candidate = base / candidate
    try:
        resolved = candidate.resolve()
    except OSError:  # pragma: no cover - defensive; resolve rarely raises
        return keys
    keys["resolved"] = resolved.as_posix()
    try:
        keys["portable"] = portable_path(resolved, base)
    except DatasetEvidenceError:
        pass
    return keys


def _identity_table(values: Sequence[str], base: Path) -> dict[str, dict[str, str]]:
    return {str(value): _identity_keys(str(value), base) for value in values}


def _compare_identity_sets(
    left: dict[str, dict[str, str]], right: dict[str, dict[str, str]]
) -> dict[str, list[dict[str, Any]]]:
    """Exact and ambiguous matches between two recorded identity sets."""
    exact: list[dict[str, Any]] = []
    ambiguous: list[dict[str, Any]] = []
    for left_value, left_keys in sorted(left.items()):
        for right_value, right_keys in sorted(right.items()):
            shared = sorted(
                key
                for key in ("resolved", "portable", "recorded")
                if key in left_keys and left_keys[key] == right_keys.get(key)
            )
            if shared:
                exact.append(
                    {
                        "left": left_value,
                        "right": right_value,
                        "matched_on": shared,
                    }
                )
                continue
            if left_keys["name"] == right_keys["name"]:
                ambiguous.append(
                    {
                        "left": left_value,
                        "right": right_value,
                        "matched_on": ["name"],
                    }
                )
    return {"exact": exact, "ambiguous": ambiguous}


# --- dataset loading -----------------------------------------------------------


def _verified_dataset(
    manifest_path: Path, base: Path
) -> tuple[dict[str, Any], dict[str, Any], str]:
    """Load, verify, and resolve one dataset manifest; fail closed on mismatch."""
    try:
        manifest = load_manifest(manifest_path)
        manifest_sha256 = sha256_file(manifest_path)
        outcome = verify_manifest(manifest, base=base, manifest_sha256=manifest_sha256)
    except DatasetEvidenceError as exc:
        raise _data_error(
            f"dataset manifest could not be used ({exc.category}): {exc}"
        ) from exc
    if not outcome["verified"]:
        kinds = ", ".join(sorted(set(outcome["categories"])))
        raise _data_error(
            f"dataset manifest verification failed ({kinds}); refusing to "
            "evaluate on unverified data"
        )
    return manifest, outcome, manifest_sha256


def _dataset_identity(
    manifest_path: Path,
    manifest: dict[str, Any],
    outcome: dict[str, Any],
    manifest_sha256: str,
    base: Path,
) -> dict[str, Any]:
    recorded = [str(entry["source"]) for entry in manifest["source_files"]]
    return {
        "manifest_format_version": manifest["manifest_format_version"],
        "manifest_sha256": manifest_sha256,
        "manifest_location": _portable_label(manifest_path, base),
        "dataset_id": manifest["dataset_id"],
        "corpus_sha256": manifest["corpus_sha256"],
        "corpus_sha256_kind": "portable_dataset_manifest_v1",
        "hash_algorithm": manifest["hash_algorithm"],
        "canonicalization": manifest["canonicalization"],
        "feature_order": list(manifest["feature_order"]),
        "input_file_count": len(recorded),
        "input_files": [
            {
                "source": entry["source"],
                "row_kind": entry["row_kind"],
                "sha256": entry["sha256"],
                "size_bytes": entry["size_bytes"],
                "row_count": entry["row_count"],
                "phase_counts": entry["phase_counts"],
                "source_runs": entry["source_runs"],
            }
            for entry in manifest["source_files"]
        ],
        "source_runs": sorted(
            {run for entry in manifest["source_files"] for run in entry["source_runs"]}
        ),
        "verification": {
            "verified": True,
            "category": outcome["category"],
            "checked_file_count": outcome["checked_file_count"],
            "expected_file_count": outcome["expected_file_count"],
            "mismatch_count": outcome["mismatch_count"],
            "mismatches": outcome["mismatches"],
            "manifest_format_version": outcome["manifest_format_version"],
        },
        "note": (
            "identity/integrity of the dataset available to the verifier; a "
            "manifest does not prove that a dataset which no longer exists still "
            "exists"
        ),
    }


def _coverage_from_manifest(manifest: dict[str, Any]) -> dict[str, Any]:
    """Coverage from verified manifest metadata; no observation is loaded."""
    counts = {
        phase: {
            "sources": sum(
                1
                for entry in manifest["source_files"]
                if int(entry["phase_counts"].get(phase, 0))
            ),
            "rows": sum(
                int(entry["phase_counts"].get(phase, 0))
                for entry in manifest["source_files"]
            ),
        }
        for phase in PHASES
    }
    return {
        "source": "manifest_phase_counts",
        "independent_sources": counts["normal"]["sources"],
        "normal_sources": counts["normal"]["sources"],
        "normal_rows": counts["normal"]["rows"],
        "degraded_sources": counts["degraded"]["sources"],
        "degraded_rows": counts["degraded"]["rows"],
        "recovery_sources": counts["recovery"]["sources"],
        "recovery_rows": counts["recovery"]["rows"],
    }


def _coverage_deficiencies(coverage: dict[str, Any]) -> list[str]:
    deficiencies: list[str] = []
    if coverage["normal_sources"] < MINIMUM_INDEPENDENT_SOURCES:
        deficiencies.append(
            f"only {coverage['normal_sources']} independent normal source/run(s); "
            f"{MINIMUM_INDEPENDENT_SOURCES} are required before superiority may "
            "be claimed"
        )
    if coverage["degraded_rows"] < 1:
        deficiencies.append("the evaluation dataset records no degraded observations")
    if coverage["recovery_rows"] < 1:
        deficiencies.append("the evaluation dataset records no recovery observations")
    return deficiencies


def _load_stream_rows(
    manifest: dict[str, Any], base: Path
) -> tuple[dict[str, dict[str, list]], dict[str, int]]:
    """Load evaluation rows grouped by manifest source file and phase.

    Grouping is anchored to the verified manifest entry (a source/run for
    telemetry inputs), never to filesystem discovery, so the reported analysis
    unit is exactly the unit the manifest identified. Rows whose
    ``experiment_phase`` is absent are recorded as unlabelled and are evaluated
    in no stream: they are neither normal, degraded, nor recovery evidence.
    """
    grouped: dict[str, dict[str, list]] = {phase: {} for phase in PHASES}
    unlabelled = 0
    for entry in manifest["source_files"]:
        source = str(entry["source"])
        path = resolve_portable(source, base)
        counts = entry["phase_counts"]
        unlabelled += int(counts.get("unlabelled", 0))
        if int(counts.get("normal", 0)):
            grouped["normal"][source] = training.load_normal_rows([path])
        for phase in ("degraded", "recovery"):
            if not int(counts.get(phase, 0)):
                continue
            rows = training.load_phase_rows([path], phase)
            if rows:
                grouped[phase][source] = rows
    return grouped, {"unlabelled_rows_not_evaluated": unlabelled}


def _load_calibration_rows(manifest: dict[str, Any], base: Path) -> dict[str, list]:
    """Load calibration normal rows per source; every source must contribute."""
    grouped: dict[str, list] = {}
    for entry in manifest["source_files"]:
        source = str(entry["source"])
        if not int(entry["phase_counts"].get("normal", 0)):
            raise _data_error(
                f"calibration dataset source {source!r} records no normal "
                "observations; the calibration set must supply normal rows"
            )
        path = resolve_portable(source, base)
        grouped[source] = training.load_normal_rows([path])
    total = sum(len(rows) for rows in grouped.values())
    if total < 2:
        raise _data_error(
            "calibration dataset must contain at least two normal observations "
            "so a threshold can be derived"
        )
    return grouped


# --- scoring -------------------------------------------------------------------


def _candidate_replay(model, normalization, rows: Sequence) -> list[dict[str, Any]]:
    """Score rows through the real runtime detector, from a cold state."""
    return training.replay_autoencoder(model, normalization, [], rows)


def _baseline_replay(
    calibration_vectors: Sequence[Sequence[float]], rows: Sequence
) -> list[dict[str, Any]]:
    """Score rows with the established mean-vector baseline under the same policy."""
    return training.replay_baseline(calibration_vectors, [], rows)


def _stream_metrics(flags: Sequence[bool]) -> dict[str, Any]:
    total = len(flags)
    flagged = sum(1 for flag in flags if flag)
    return {
        "rows": total,
        "flagged": flagged,
        "flagged_rate": (flagged / total) if total else None,
    }


def _per_source_metrics(
    scores: dict[str, list[float]], threshold: float
) -> dict[str, dict[str, Any]]:
    """Per-source comparable metrics: flag when the fixed threshold is exceeded.

    The threshold comes from the calibration set only and is identical for every
    source and observation of a method; it is never derived from the evaluation
    observations.
    """
    return {
        source: _stream_metrics([float(value) > threshold for value in values])
        for source, values in sorted(scores.items())
    }


def _per_source_runtime(
    decisions: dict[str, list[dict[str, Any]]],
) -> dict[str, dict[str, Any]]:
    """Per-source runtime-policy metrics: the policy state machine's decision."""
    return {
        source: _stream_metrics([bool(item["is_anomaly"]) for item in items])
        for source, items in sorted(decisions.items())
    }


def _aggregate_stream(per_source: dict[str, dict[str, Any]]) -> dict[str, Any]:
    rows = sum(int(entry["rows"]) for entry in per_source.values())
    flagged = sum(int(entry["flagged"]) for entry in per_source.values())
    return {
        "sources": len(per_source),
        "rows": rows,
        "flagged": flagged,
        "flagged_rate": (flagged / rows) if rows else None,
    }


def _stream_section(
    stream: str,
    per_source: dict[str, dict[str, Any]],
    score_distribution: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stream summary with the explicit naming the phase requires."""
    aggregate = _aggregate_stream(per_source)
    section = {
        "sources": aggregate["sources"],
        "rows": aggregate["rows"],
        "flagged": aggregate["flagged"],
        "flagged_rate": aggregate["flagged_rate"],
        "by_source": per_source,
    }
    if score_distribution is not None:
        section["score_distribution"] = score_distribution
    if stream == "normal":
        section["false_positives"] = aggregate["flagged"]
        section["false_positive_rate"] = aggregate["flagged_rate"]
    elif stream == "degraded":
        section["detections"] = aggregate["flagged"]
        section["detection_rate"] = aggregate["flagged_rate"]
        section["false_negatives"] = aggregate["rows"] - aggregate["flagged"]
    elif stream == "recovery":
        section["detections"] = aggregate["flagged"]
        section["detection_rate"] = aggregate["flagged_rate"]
        section["missed"] = aggregate["rows"] - aggregate["flagged"]
    else:  # pragma: no cover - guarded by PHASES
        raise EvaluationError(f"unknown evaluation stream: {stream}")
    return section


def _source_tradeoff(
    comparable: dict[str, dict[str, dict[str, Any]]],
) -> dict[str, Any]:
    """Phase 0.13 trade-off counted with the source/run as the analysis unit."""
    sources = sorted(
        set(comparable["candidate"]["normal"])
        | set(comparable["baseline"]["normal"])
        | set(comparable["candidate"]["degraded"])
        | set(comparable["baseline"]["degraded"])
        | set(comparable["candidate"]["recovery"])
        | set(comparable["baseline"]["recovery"])
    )

    def flagged(stream: str, method: str, source: str) -> int:
        entry = comparable[method][stream].get(source)
        return int(entry["flagged"]) if entry else 0

    def present(stream: str, source: str) -> bool:
        return any(
            source in comparable[method][stream] for method in ("candidate", "baseline")
        )

    improved: list[dict[str, Any]] = []
    regressed: list[dict[str, Any]] = []
    neutral: list[dict[str, Any]] = []
    for source in sources:
        candidate_normal = flagged("normal", "candidate", source)
        baseline_normal = flagged("normal", "baseline", source)
        candidate_degraded = flagged("degraded", "candidate", source)
        baseline_degraded = flagged("degraded", "baseline", source)
        candidate_recovery = flagged("recovery", "candidate", source)
        baseline_recovery = flagged("recovery", "baseline", source)
        record = {
            "source": source,
            "candidate_normal_false_positives": candidate_normal,
            "baseline_normal_false_positives": baseline_normal,
            "candidate_degraded_detections": candidate_degraded,
            "baseline_degraded_detections": baseline_degraded,
            "candidate_recovery_detections": candidate_recovery,
            "baseline_recovery_detections": baseline_recovery,
        }
        normal_regression = candidate_normal > baseline_normal
        degraded_regression = (
            candidate_degraded < baseline_degraded
            and candidate_normal >= baseline_normal
        )
        recovery_regression = (
            present("recovery", source)
            and candidate_recovery < baseline_recovery
            and candidate_normal >= baseline_normal
        )
        is_improvement = (
            (candidate_degraded > baseline_degraded and candidate_normal <= baseline_normal)
            or (candidate_degraded == baseline_degraded and candidate_normal < baseline_normal)
        )
        if normal_regression or degraded_regression or recovery_regression:
            regressed.append({**record, "reason": "regression"})
        elif is_improvement:
            improved.append({**record, "reason": "tradeoff_improvement"})
        else:
            neutral.append({**record, "reason": "no_measured_difference"})
    return {
        "rule": SOURCE_TRADEOFF_RULE,
        "analysis_unit": "source/run",
        "sources": len(sources),
        "improved_sources": [item["source"] for item in improved],
        "improved_source_count": len(improved),
        "regressed_sources": [item["source"] for item in regressed],
        "regressed_source_count": len(regressed),
        "neutral_sources": [item["source"] for item in neutral],
        "neutral_source_count": len(neutral),
        "details": [*improved, *regressed, *neutral],
    }


# --- verdict -------------------------------------------------------------------


def _verdict(
    *,
    independence: dict[str, Any],
    coverage: dict[str, Any],
    tradeoff: dict[str, Any],
    comparable_sections: dict[str, Any],
    comparison_computed: bool = True,
) -> dict[str, Any]:
    """Derive the machine-readable verdict from explicit, conservative rules."""
    reasons: list[str] = []
    provenance_check = independence.get("training_source_provenance") or {}
    checks: dict[str, Any] = {
        "comparison_computed": comparison_computed,
        "independence_established": bool(independence["established"]),
        "training_source_provenance_valid": provenance_check.get("valid"),
        "training_source_provenance_category": provenance_check.get("category"),
        "independent_evaluation_sources": coverage["independent_sources"],
        "minimum_independent_sources": MINIMUM_INDEPENDENT_SOURCES,
        "coverage_sufficient": bool(coverage["sufficient"]),
        "candidate_improved_sources": (
            tradeoff["improved_source_count"] if comparison_computed else None
        ),
        "candidate_regressed_sources": (
            tradeoff["regressed_source_count"] if comparison_computed else None
        ),
        "candidate_neutral_sources": (
            tradeoff["neutral_source_count"] if comparison_computed else None
        ),
        "aggregate_normal_false_positives": (
            {
                "candidate": comparable_sections["candidate"]["normal"][
                    "false_positives"
                ],
                "baseline": comparable_sections["baseline"]["normal"]["false_positives"],
            }
            if comparison_computed
            else None
        ),
        "runtime_policy_used_for_verdict": False,
        "threshold_tuned_on_evaluation_data": False,
        "statistical_significance_claimed": False,
    }

    if not independence["established"]:
        if provenance_check.get("valid") is False:
            reasons.append(
                "the artifact's recorded training-source provenance is not "
                f"usable ({provenance_check.get('category')}), so independence "
                "cannot be established and nothing was scored"
            )
        elif overlap := independence.get("overlap") or {}:
            if overlap.get("training_evaluation"):
                reasons.append(
                    "exact overlap between training and evaluation source/run "
                    f"identities (status: {independence['status']})"
                )
            if overlap.get("calibration_evaluation"):
                reasons.append(
                    "exact overlap between calibration and evaluation source/run "
                    f"identities (status: {independence['status']})"
                )
            ambiguous = independence.get("ambiguous_matches") or {}
            if ambiguous.get("training_evaluation"):
                reasons.append(
                    "ambiguous basename-only match between training and evaluation "
                    f"identities (status: {independence['status']})"
                )
            if ambiguous.get("calibration_evaluation"):
                reasons.append(
                    "ambiguous basename-only match between calibration and evaluation "
                    f"identities (status: {independence['status']})"
                )
            if not any(
                overlap.get(key) or ambiguous.get(key)
                for key in ("training_evaluation", "calibration_evaluation")
            ):
                reasons.append(
                    "independence between the artifact's training sources and the "
                    f"evaluation sources is not established ({independence['status']})"
                )
        else:
            reasons.append(
                "independence between the artifact's training sources and the "
                f"evaluation sources is not established ({independence['status']})"
            )
        verdict = VERDICT_INVALID
    elif not coverage["sufficient"]:
        reasons.extend(coverage["deficiencies"])
        verdict = VERDICT_INCONCLUSIVE
    elif tradeoff["improved_source_count"] >= 2 and tradeoff["regressed_source_count"] == 0:
        candidate_fp = int(comparable_sections["candidate"]["normal"]["false_positives"])
        baseline_fp = int(comparable_sections["baseline"]["normal"]["false_positives"])
        if candidate_fp <= baseline_fp:
            reasons.append(
                f"{tradeoff['improved_source_count']} independent source/run(s) "
                "improved under the comparable trade-off rule with no regressed "
                "source/run and no aggregate normal false-positive increase"
            )
            verdict = VERDICT_SUPERIORITY
        else:
            reasons.append(
                "source-level results favour the candidate but aggregate normal "
                "false positives increased"
            )
            verdict = VERDICT_INCONCLUSIVE
    elif tradeoff["improved_source_count"] == 0 and tradeoff["regressed_source_count"] == 0:
        reasons.append(
            "no independent source/run showed a measured difference under the "
            "comparable rule"
        )
        verdict = VERDICT_NO_ADVANTAGE
    else:
        reasons.append(
            "source-level results are mixed "
            f"({tradeoff['improved_source_count']} improved, "
            f"{tradeoff['regressed_source_count']} regressed)"
        )
        verdict = VERDICT_INCONCLUSIVE

    statements = {
        VERDICT_SUPERIORITY: (
            "the candidate demonstrated a repeated detection-quality advantage "
            "over the mean-vector baseline on this independent evaluation "
            "dataset under the comparable rule; this is a comparative "
            "measurement on the supplied data, not a production-quality claim"
        ),
        VERDICT_NO_ADVANTAGE: (
            "the candidate did not demonstrate a detection-quality advantage "
            "over the established mean-vector baseline on this independent "
            "evaluation dataset"
        ),
        VERDICT_INCONCLUSIVE: (
            "the evaluation is inconclusive: the independent evidence does not "
            "support either superiority or a clean no-advantage statement"
        ),
        VERDICT_INVALID: (
            "the evaluation is invalid: the independence invariant could not be "
            "established, so no detection-quality conclusion may be drawn"
        ),
    }
    return {
        "verdict": verdict,
        "is_superiority_evidence": verdict == VERDICT_SUPERIORITY,
        "basis": "model_quality_comparison",
        "rule": VERDICT_RULE,
        "checks": checks,
        "reasons": reasons,
        "statement": statements[verdict],
    }


# --- evaluation ----------------------------------------------------------------


def _empty_report(
    *,
    code_commit: str | None,
    dataset_base_dir: Path,
    code_provenance_values: dict[str, Any],
) -> dict[str, Any]:
    return {
        "phase": "0.23",
        "evaluation_format_version": EVALUATION_FORMAT_VERSION,
        "objective": (
            "Independently evaluate an explicitly supplied candidate detector "
            "artifact against the established mean-vector baseline on a verified, "
            "leakage-resistant evaluation dataset, and report a conservative "
            "machine-readable verdict. No retraining, no promotion, no serving."
        ),
        "code_commit": code_commit,
        "code_provenance": code_provenance_values,
        "dataset_base_dir": dataset_base_dir.as_posix(),
        "configuration": {
            "feature_order": list(FEATURE_ORDER),
            "runtime_architecture": list(RUNTIME_ARCHITECTURE),
            "threshold_rule": dict(RUNTIME_THRESHOLD_RULE),
            "model_quality_rule": MODEL_QUALITY_RULE,
            "runtime_policy_rule": RUNTIME_POLICY_RULE,
            "source_tradeoff_rule": SOURCE_TRADEOFF_RULE,
            "independence_rule": INDEPENDENCE_RULE,
            "minimum_independent_sources": MINIMUM_INDEPENDENT_SOURCES,
            "analysis_unit": "source/run",
            "promotion_status_of_evaluated_artifact": None,
        },
    }


def _independence_failure_reasons(independence: dict[str, Any]) -> list[str]:
    """Stable-order list of specific independence conditions that failed.

    Each entry identifies one concrete reason the independence gate refused
    scoring. Conditions are reported in a fixed order so the list is
    deterministic: provenance usability first, then exact/ambiguous
    training/evaluation, then exact/ambiguous calibration/evaluation.
    """
    reasons: list[str] = []
    provenance = independence.get("training_source_provenance") or {}
    if provenance.get("valid") is False:
        reasons.append(
            f"training source provenance is not usable ({provenance.get('category', 'unknown')})"
        )
    elif not independence.get("training_sources_recorded"):
        reasons.append("no training sources were recorded in the artifact manifest")
    overlap = independence.get("overlap") or {}
    ambiguous = independence.get("ambiguous_matches") or {}
    if overlap.get("training_evaluation"):
        reasons.append(
            "exact overlap between training and evaluation source/run identities"
        )
    if ambiguous.get("training_evaluation"):
        reasons.append(
            "ambiguous basename-only match between training and evaluation identities"
        )
    if overlap.get("calibration_evaluation"):
        reasons.append(
            "exact overlap between calibration and evaluation source/run identities"
        )
    if ambiguous.get("calibration_evaluation"):
        reasons.append(
            "ambiguous basename-only match between calibration and evaluation identities"
        )
    if not reasons:
        reasons.append("independence could not be established")
    return reasons


def _independence_failure_text(reasons: list[str]) -> str:
    """Human-readable summary of specific independence failures."""
    if len(reasons) == 1:
        return f"independence is not established: {reasons[0]}"
    joined = "; ".join(reasons)
    return f"independence is not established: {joined}"


def evaluate_candidate(
    *,
    artifact_manifest: Path,
    dataset_manifest: Path,
    calibration_manifest: Path,
    evidence_json: Path,
    evidence_markdown: Path,
    weights_path: Path | None = None,
    dataset_base_dir: Path | None = None,
    code_commit: str | None = None,
    progress=lambda message: None,
) -> dict[str, Any]:
    """Evaluate one explicit candidate artifact on one verified independent dataset.

    Verification failures raise ``DataError`` and write nothing. Independence
    failures do not raise: they produce an explicitly invalid record (verdict
    ``invalid_evaluation``) so the refusal is auditable, and the caller exits
    non-zero.
    """
    base = Path(dataset_base_dir) if dataset_base_dir else PROJECT_ROOT
    artifact_manifest = Path(artifact_manifest)
    provenance = code_provenance(code_commit)
    report = _empty_report(
        code_commit=code_commit,
        dataset_base_dir=base,
        code_provenance_values=provenance,
    )

    # --- dataset identity (fail closed, before any scoring) ------------------
    progress("verifying evaluation dataset manifest")
    eval_manifest, eval_outcome, eval_sha256 = _verified_dataset(
        Path(dataset_manifest), base
    )
    calibration, calibration_outcome, calibration_sha256 = _verified_dataset(
        Path(calibration_manifest), base
    )
    report["dataset"] = _dataset_identity(
        Path(dataset_manifest), eval_manifest, eval_outcome, eval_sha256, base
    )
    report["calibration_dataset"] = _dataset_identity(
        Path(calibration_manifest), calibration, calibration_outcome, calibration_sha256, base
    )

    # --- candidate identity (explicit artifact only) -------------------------
    progress("validating candidate artifact")
    if not artifact_manifest.is_file():
        raise _data_error(f"artifact manifest not found: {artifact_manifest}")
    artifact_sha256 = sha256_file(artifact_manifest)
    try:
        loaded = load_detector_artifact(
            manifest_path=artifact_manifest,
            weights_path=weights_path,
            require_approved=False,
        )
    except Exception as exc:  # ArtifactError family: never fall back silently
        raise _data_error(f"candidate artifact rejected: {exc}") from exc
    manifest = loaded.manifest
    approved_only_rejection: str | None = None
    approved_only_category: str | None = None
    try:
        manifest.require_approved()
    except Exception as exc:  # approved-only validation is a recorded probe only
        approved_only_rejection = str(exc)
        approved_only_category = getattr(exc, "category", type(exc).__name__)
    training_provenance = dict(manifest.training_provenance)
    if manifest.format_version != ARTIFACT_FORMAT_VERSION:
        raise _data_error(
            f"artifact format version {manifest.format_version!r} is not supported "
            f"by this evaluator (supports {ARTIFACT_FORMAT_VERSION})"
        )
    report["artifact"] = {
        "artifact_id": manifest.artifact_id,
        "format_version": manifest.format_version,
        "supported_format_version": ARTIFACT_FORMAT_VERSION,
        "model_type": manifest.model_type,
        "architecture": list(manifest.architecture),
        "feature_order": list(manifest.feature_order),
        "promotion_status": manifest.promotion_status,
        "weights_sha256": manifest.weights_sha256,
        "weights_file": manifest.weights_file,
        "weights_path": loaded.weights_path,
        "manifest_path": artifact_manifest.as_posix(),
        "manifest_sha256": artifact_sha256,
        "normalization": manifest.normalization.to_dict(),
        "threshold_rule": dict(manifest.threshold_rule),
        "training_provenance": training_provenance,
        "artifact_training_execution_commit": training_provenance.get(
            "training_execution_commit"
        ),
        "artifact_source_commit": training_provenance.get("artifact_source_commit"),
        "evaluation_execution_commit": provenance["training_execution_commit"],
        "approved_only_validation": {
            "accepted": approved_only_rejection is None,
            "rejection_category": approved_only_category,
            "rejection_reason": approved_only_rejection,
            "note": (
                "evaluation deliberately admits draft artifacts; this probe "
                "records that the artifact was not silently treated as approved"
            ),
        },
        "integrity_verified": True,
        "weights_file_present": True,
        "state_dict_loaded_strictly": True,
        "weights_sha256_matches_manifest": True,
        "note": (
            "the evaluated model is exactly this artifact's weights; nothing was "
            "retrained, modified, promoted, or served"
        ),
    }
    report["configuration"]["promotion_status_of_evaluated_artifact"] = (
        manifest.promotion_status
    )

    # --- independence ---------------------------------------------------------
    # The recorded provenance is validated before it can yield identities: a
    # malformed, missing, or empty list can never establish independence, and a
    # bare string is rejected rather than iterated into character identities.
    training_source_provenance = _validate_training_sources(training_provenance)
    training_sources = training_source_provenance["sources"]
    report["artifact"]["training_source_provenance"] = training_source_provenance
    evaluation_sources = [
        str(entry["source"]) for entry in eval_manifest["source_files"]
    ]
    eval_manifest_sources = set(evaluation_sources)
    evaluation_runs = sorted(
        {
            str(run)
            for entry in eval_manifest["source_files"]
            for run in entry["source_runs"]
        }
    )
    # Source-file identity and source/run identity coincide for telemetry
    # manifests, and candidate manifests additionally record the originating
    # telemetry files as source_runs; comparing against both keeps a training
    # source that appears only as a run label from slipping past the check.
    evaluation_identity_values = sorted(set(evaluation_sources) | set(evaluation_runs))
    calibration_sources = [
        str(entry["source"]) for entry in calibration["source_files"]
    ]
    calibration_runs = sorted(
        {
            str(run)
            for entry in calibration["source_files"]
            for run in entry["source_runs"]
        }
    )
    # Calibration identity is symmetric with evaluation identity: the union of
    # recorded source-file paths and recorded source/run identities. A prepared
    # candidate manifest may record the originating telemetry file only as a
    # source/run, so omitting source_runs would let a shared lineage slip past.
    calibration_identity_values = sorted(set(calibration_sources) | set(calibration_runs))
    training_table = _identity_table(training_sources, base)
    evaluation_table = _identity_table(evaluation_identity_values, base)
    calibration_table = _identity_table(calibration_identity_values, base)
    training_vs_evaluation = _compare_identity_sets(training_table, evaluation_table)
    calibration_vs_evaluation = _compare_identity_sets(calibration_table, evaluation_table)
    training_vs_calibration = _compare_identity_sets(training_table, calibration_table)

    overlap = {
        "training_evaluation": training_vs_evaluation["exact"],
        "calibration_evaluation": calibration_vs_evaluation["exact"],
        "training_calibration": training_vs_calibration["exact"],
    }
    ambiguous = {
        "training_evaluation": training_vs_evaluation["ambiguous"],
        "calibration_evaluation": calibration_vs_evaluation["ambiguous"],
    }
    notes: list[str] = []
    if not training_source_provenance["valid"]:
        notes.append(
            "the artifact's recorded training-source provenance is not usable "
            f"({training_source_provenance['category']}): "
            f"{training_source_provenance['detail']}; independence cannot be "
            "established and the evaluation is invalid"
        )
    if overlap["training_evaluation"]:
        notes.append("evaluation observations come from a source/run the artifact was trained on")
    if overlap["calibration_evaluation"]:
        notes.append("the calibration and evaluation datasets share a source/run")
    if ambiguous["training_evaluation"] or ambiguous["calibration_evaluation"]:
        notes.append(
            "a source identity matched on basename only; the identity is "
            "ambiguous and treated as a violation rather than ignored"
        )
    if overlap["training_calibration"]:
        notes.append(
            "calibration overlaps the artifact's training sources; this is "
            "expected when calibration replays the fitting data and is reported "
            "for transparency, not treated as leakage into the evaluation"
        )
    established = (
        bool(training_source_provenance["valid"])
        and bool(training_sources)
        and not overlap["training_evaluation"]
        and not ambiguous["training_evaluation"]
        and not overlap["calibration_evaluation"]
        and not ambiguous["calibration_evaluation"]
    )
    independence = {
        "invariant": "training source/run set ∩ independent evaluation source/run set = empty",
        "analysis_unit": "source/run",
        "rule": INDEPENDENCE_RULE,
        "training_sources_recorded": bool(training_sources),
        "training_sources": sorted(training_sources),
        "training_source_provenance": training_source_provenance,
        "evaluation_sources": sorted(evaluation_sources),
        "evaluation_source_runs": evaluation_runs,
        "evaluation_identity_values": evaluation_identity_values,
        "evaluation_identity_scope": (
            "recorded source files and recorded source/run identities"
        ),
        "calibration_sources": sorted(calibration_sources),
        "calibration_source_runs": calibration_runs,
        "calibration_identity_values": calibration_identity_values,
        "calibration_identity_scope": (
            "recorded source files and recorded source/run identities"
        ),
        "counts": {
            "training_sources": len(training_sources),
            "evaluation_sources": len(evaluation_sources),
            "evaluation_source_runs": len(evaluation_runs),
            "calibration_sources": len(calibration_sources),
            "calibration_source_runs": len(calibration_runs),
            "training_evaluation_overlap": len(overlap["training_evaluation"]),
            "calibration_evaluation_overlap": len(overlap["calibration_evaluation"]),
            "training_calibration_overlap": len(overlap["training_calibration"]),
        },
        "overlap": overlap,
        "ambiguous_matches": ambiguous,
        "training_evaluation_disjoint": (
            not overlap["training_evaluation"]
            and not ambiguous["training_evaluation"]
        ),
        "calibration_evaluation_disjoint": (
            not overlap["calibration_evaluation"]
            and not ambiguous["calibration_evaluation"]
        ),
        "established": established,
        "status": (
            "established"
            if established
            else ("violated" if (
                overlap["training_evaluation"]
                or ambiguous["training_evaluation"]
                or overlap["calibration_evaluation"]
                or ambiguous["calibration_evaluation"]
            ) else "unestablished")
        ),
        "notes": notes,
    }
    report["independence"] = independence
    progress(
        "independence: "
        + ("established" if established else f"not established ({independence['status']})")
    )
    coverage = _coverage_from_manifest(eval_manifest)
    coverage["sufficient"] = not _coverage_deficiencies(coverage)
    coverage["deficiencies"] = _coverage_deficiencies(coverage)
    coverage["minimum_independent_sources"] = MINIMUM_INDEPENDENT_SOURCES
    report["coverage"] = coverage

    if not established:
        # Refusal path: no observation is loaded and nothing is scored, so an
        # invalid evaluation can never smuggle a comparison result. An explicit
        # invalid record is still written so the refusal is auditable.
        independence_failure_reasons = _independence_failure_reasons(independence)
        reason_text = _independence_failure_text(independence_failure_reasons)
        report["model_quality_comparison"] = {
            "computed": False,
            "comparison_validity": "not_computed",
            "reason": reason_text,
            "independence_failure_reasons": independence_failure_reasons,
        }
        report["runtime_policy_replay"] = {
            "computed": False,
            "comparison_validity": "not_computed",
            "is_superiority_evidence": False,
            "reason": reason_text,
            "independence_failure_reasons": independence_failure_reasons,
        }
        report["per_source_results"] = {}
        report["evaluation_repetition"] = {
            "note": (
                "no observation was scored; row evaluation count != independent "
                "experiment count. Source/run is the analysis unit."
            ),
            "analysis_unit": "source/run",
            "independent_evaluation_sources": coverage["normal_sources"],
            "views": 0,
        }
        report["workload_context"] = {
            "computed": False,
            "role": (
                "context only: request rate is never a detector feature and never "
                "modifies a score or a threshold"
            ),
        }
        report["verdict"] = _verdict(
            independence=independence,
            coverage=coverage,
            tradeoff={
                "improved_source_count": 0,
                "regressed_source_count": 0,
                "neutral_source_count": 0,
            },
            comparable_sections={
                "candidate": {"normal": {"false_positives": 0}},
                "baseline": {"normal": {"false_positives": 0}},
            },
            comparison_computed=False,
        )
        report["limitations"] = list(LIMITATIONS)
        report["evaluation_id"] = _evaluation_id(report)
        report["generated_utc"] = datetime.now(timezone.utc).isoformat()
        report["evidence_availability"] = {
            "raw_evidence_tracked_in_git": False,
            "generated_paths": {
                "json": Path(evidence_json).as_posix(),
                "markdown": Path(evidence_markdown).as_posix(),
            },
            "note": (
                "an explicitly invalid record was written because the evaluation "
                "refused to compare on non-independent data; nothing was scored, "
                "promoted, or served"
            ),
        }
        training._write_json(Path(evidence_json), report)
        Path(evidence_markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(evidence_markdown).write_text(
            render_markdown(report), encoding="utf-8", newline="\n"
        )
        progress(f"verdict: {report['verdict']['verdict']}")
        return report

    # --- data loading ---------------------------------------------------------
    progress("loading calibration and evaluation rows")
    calibration_rows = _load_calibration_rows(calibration, base)
    calibration_all = [row for rows in calibration_rows.values() for row in rows]
    stream_rows, unlabelled = _load_stream_rows(eval_manifest, base)
    coverage_counts = {
        phase: {
            "sources": len(stream_rows[phase]),
            "rows": sum(len(rows) for rows in stream_rows[phase].values()),
        }
        for phase in PHASES
    }
    coverage = _coverage_from_manifest(eval_manifest)
    coverage["source"] = "loaded_rows"
    coverage["independent_sources"] = coverage_counts["normal"]["sources"]
    coverage["unlabelled_rows_not_evaluated"] = unlabelled[
        "unlabelled_rows_not_evaluated"
    ]
    coverage["sufficient"] = not _coverage_deficiencies(coverage)
    coverage["deficiencies"] = _coverage_deficiencies(coverage)
    coverage["minimum_independent_sources"] = MINIMUM_INDEPENDENT_SOURCES

    # --- scoring --------------------------------------------------------------
    progress("scoring candidate (supplied weights only) and mean-vector baseline")
    calibration_vectors = [
        manifest.normalization.transform_vector(row.raw) for row in calibration_all
    ]
    model = loaded.model
    normalization = manifest.normalization

    # The comparable view reuses the Phase 0.21 offline rule exactly: the
    # candidate is scored with the runtime model's reconstruction error and the
    # baseline with the mean-vector error, both over the *same* normalized
    # evaluation vectors, so the two score distributions live in one space.
    candidate_calibration_errors = training.runtime_errors(model, calibration_vectors)
    candidate_threshold = training.training_threshold(candidate_calibration_errors)
    baseline_calibration_errors = training.mean_baseline_errors(
        calibration_vectors, calibration_vectors
    )
    baseline_threshold = training.training_threshold(baseline_calibration_errors)

    comparable_scores: dict[str, dict[str, dict[str, list[float]]]] = {
        method: {phase: {} for phase in PHASES} for method in ("candidate", "baseline")
    }
    runtime_decisions: dict[str, dict[str, dict[str, list[dict[str, Any]]]]] = {
        method: {phase: {} for phase in PHASES} for method in ("candidate", "baseline")
    }
    for phase in PHASES:
        for source, rows in sorted(stream_rows[phase].items()):
            vectors = [normalization.transform_vector(row.raw) for row in rows]
            comparable_scores["candidate"][phase][source] = training.runtime_errors(
                model, vectors
            )
            comparable_scores["baseline"][phase][source] = (
                training.mean_baseline_errors(calibration_vectors, vectors)
            )
            # The runtime-policy replay keeps the established Phase 0.21 helpers:
            # the real detector for the candidate and the equivalent policy state
            # machine (whose scores sit in raw feature units) for the baseline.
            # That mismatch is this view's documented score-scale interaction,
            # which is exactly why it is never a model-quality verdict.
            runtime_decisions["candidate"][phase][source] = _candidate_replay(
                model, normalization, rows
            )
            runtime_decisions["baseline"][phase][source] = _baseline_replay(
                calibration_vectors, rows
            )

    comparable = {
        "candidate": {
            phase: _per_source_metrics(
                comparable_scores["candidate"][phase], candidate_threshold
            )
            for phase in PHASES
        },
        "baseline": {
            phase: _per_source_metrics(
                comparable_scores["baseline"][phase], baseline_threshold
            )
            for phase in PHASES
        },
    }
    runtime = {
        method: {
            phase: _per_source_runtime(runtime_decisions[method][phase])
            for phase in PHASES
        }
        for method in ("candidate", "baseline")
    }



    comparable_sections = {
        method: {
            phase: _stream_section(
                phase,
                comparable[method][phase],
                training.distribution(
                    [
                        value
                        for values in comparable_scores[method][phase].values()
                        for value in values
                    ]
                ),
            )
            for phase in PHASES
        }
        for method in ("candidate", "baseline")
    }
    runtime_sections = {
        method: {
            phase: _stream_section(
                phase,
                runtime[method][phase],
                training.distribution(
                    [
                        float(item["score"])
                        for items in runtime_decisions[method][phase].values()
                        for item in items
                    ]
                ),
            )
            for phase in PHASES
        }
        for method in ("candidate", "baseline")
    }
    tradeoff = _source_tradeoff(comparable)

    report["model_quality_comparison"] = {
        "comparison_validity": "valid_for_model_comparison",
        "methodology": MODEL_QUALITY_RULE,
        "threshold_provenance": {
            "source": "explicit calibration dataset (Phase 0.13-compatible rule)",
            "calibration_dataset_id": calibration["dataset_id"],
            "calibration_dataset_manifest_sha256": calibration_sha256,
            "calibration_sources": sorted(calibration_rows),
            "calibration_rows": len(calibration_all),
            "calibration_evaluation_disjoint": independence[
                "calibration_evaluation_disjoint"
            ],
            "candidate": {
                "threshold": candidate_threshold,
                "calibration_error_distribution": training.distribution(
                    candidate_calibration_errors
                ),
            },
            "mean_vector_baseline": {
                "threshold": baseline_threshold,
                "calibration_error_distribution": training.distribution(
                    baseline_calibration_errors
                ),
            },
            "note": (
                "no evaluation observation influenced either threshold; the "
                "evaluation set is never used for fitting or threshold selection"
            ),
        },
        "mean_vector_baseline_definition": (
            "the established baseline: the mean vector of the calibration normal "
            "rows in the artifact's normalized feature space, scored as the mean "
            "squared per-feature deviation; the same definition Phase 0.21 used "
            "against each fold's training vectors"
        ),
        "streams": comparable_sections,
        "source_tradeoff": tradeoff,
    }
    report["runtime_policy_replay"] = {
        "comparison_validity": "invalid_for_model_quality_comparison",
        "verdict": "not_comparable_due_to_score_scale",
        "is_superiority_evidence": False,
        "reason": training.RUNTIME_POLICY_SCORE_SCALE_REASON,
        "methodology": RUNTIME_POLICY_RULE,
        "cold_start": True,
        "streams": runtime_sections,
        "note": (
            "each stream is replayed from a cold state in time order, so the "
            "frozen fallback threshold applies during warm-up exactly as it "
            "would for a freshly started detector; these are operational "
            "measurements and never a detection-quality verdict"
        ),
    }
    per_source_results: dict[str, Any] = {}
    for source in sorted(
        set().union(*(set(stream_rows[phase]) for phase in PHASES))
        | set(calibration_rows)
    ):
        entry: dict[str, Any] = {
            "role": (
                "evaluation"
                if source in eval_manifest_sources
                else "calibration"
            ),
            "streams": {},
        }
        for phase in PHASES:
            if source not in stream_rows[phase]:
                continue
            entry["streams"][phase] = {
                "rows": len(stream_rows[phase][source]),
                "model_quality_comparison": {
                    "candidate_flagged": comparable["candidate"][phase][source]["flagged"],
                    "baseline_flagged": comparable["baseline"][phase][source]["flagged"],
                },
                "runtime_policy_replay": {
                    "candidate_flagged": runtime["candidate"][phase][source]["flagged"],
                    "baseline_flagged": runtime["baseline"][phase][source]["flagged"],
                },
            }
        if source in calibration_rows:
            entry["calibration_normal_rows"] = len(calibration_rows[source])
        per_source_results[source] = entry
    report["per_source_results"] = per_source_results
    report["coverage"] = coverage
    report["model_quality_comparison"]["computed"] = True
    report["runtime_policy_replay"]["computed"] = True
    report["evaluation_repetition"] = {
        "note": (
            "each evaluation observation is scored once in the comparable view "
            "and once in the runtime-policy view; row evaluation count != "
            "independent experiment count. Source/run is the analysis unit."
        ),
        "analysis_unit": "source/run",
        "independent_evaluation_sources": coverage["normal_sources"],
        "row_evaluations": {
            phase: coverage_counts[phase]["rows"] * 2 for phase in PHASES
        },
        "views": 2,
    }
    report["workload_context"] = training.workload_context(
        [
            resolve_portable(str(entry["source"]), base)
            for entry in eval_manifest["source_files"]
        ]
    )
    report["workload_context"]["role"] = (
        "context only: request rate is never a detector feature and never "
        "modifies a score or a threshold"
    )
    report["workload_context"]["confounding_note"] = (
        "achieved request rate is reported per source/run so a reader can check "
        "whether fault windows ran at a different offered load than normal "
        "windows; fault/workload confounding is a data-collection property and "
        "is never corrected, fitted, or scored here"
    )
    report["verdict"] = _verdict(
        independence=independence,
        coverage=coverage,
        tradeoff=tradeoff,
        comparable_sections=comparable_sections,
    )
    report["limitations"] = list(LIMITATIONS)
    report["evidence_availability"] = {
        "raw_evidence_tracked_in_git": False,
        "generated_paths": {
            "json": Path(evidence_json).as_posix(),
            "markdown": Path(evidence_markdown).as_posix(),
        },
        "note": (
            "generated evidence is written to the local paths above; raw "
            "telemetry and weights stay under the ignored data/telemetry/ "
            "directory and nothing here promotes or serves an artifact"
        ),
    }
    report["evaluation_id"] = _evaluation_id(report)
    progress(f"verdict: {report['verdict']['verdict']}")

    report["generated_utc"] = datetime.now(timezone.utc).isoformat()
    training._write_json(Path(evidence_json), report)
    Path(evidence_markdown).parent.mkdir(parents=True, exist_ok=True)
    Path(evidence_markdown).write_text(
        render_markdown(report), encoding="utf-8", newline="\n"
    )
    return report


def _evaluation_id(report: dict[str, Any]) -> str:
    """Deterministic identity of what was evaluated, not of when it ran."""
    digest = hashlib.sha256(
        ":".join(
            [
                str(report["artifact"]["artifact_id"]),
                str(report["artifact"]["manifest_sha256"]),
                str(report["artifact"]["weights_sha256"]),
                str(report["dataset"]["dataset_id"]),
                str(report["dataset"]["manifest_sha256"]),
                str(report["calibration_dataset"]["dataset_id"]),
                str(report["calibration_dataset"]["manifest_sha256"]),
            ]
        ).encode("utf-8")
    ).hexdigest()[:16]
    return f"ares-evaluation-{digest}"


# --- evidence rendering --------------------------------------------------------


def _fmt(value: Any, digits: int = 4) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _stream_table(candidate: dict[str, Any], baseline: dict[str, Any]) -> list[str]:
    lines = [
        "| source/run | rows | candidate flagged | candidate rate | baseline flagged | baseline rate |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    sources = sorted(set(candidate["by_source"]) | set(baseline["by_source"]))
    for source in sources:
        left = candidate["by_source"].get(source, {"rows": 0, "flagged": 0, "flagged_rate": None})
        right = baseline["by_source"].get(source, {"rows": 0, "flagged": 0, "flagged_rate": None})
        lines.append(
            f"| `{source}` | {left['rows']} | {left['flagged']} | "
            f"{_fmt(left['flagged_rate'])} | {right['flagged']} | "
            f"{_fmt(right['flagged_rate'])} |"
        )
    lines.append(
        f"| **total ({candidate['sources']} source/run(s))** | {candidate['rows']} | "
        f"{candidate['flagged']} | {_fmt(candidate['flagged_rate'])} | "
        f"{baseline['flagged']} | {_fmt(baseline['flagged_rate'])} |"
    )
    return lines


def render_markdown(report: dict[str, Any]) -> str:
    """Human-readable evidence; the conclusion can never read as certification."""
    artifact = report["artifact"]
    dataset = report["dataset"]
    calibration = report["calibration_dataset"]
    independence = report["independence"]
    comparison = report["model_quality_comparison"]
    runtime = report["runtime_policy_replay"]
    verdict = report["verdict"]
    computed = bool(comparison.get("computed"))
    streams = comparison.get("streams", {})
    runtime_streams = runtime.get("streams", {})
    tradeoff = comparison.get("source_tradeoff", {"details": []})

    lines: list[str] = []
    lines.append("# Phase 0.23 - independent detector evaluation")
    lines.append("")
    lines.append("## Conclusion")
    lines.append("")
    lines.append(f"**{verdict['verdict']}** - {verdict['statement']}")
    lines.append("")
    lines.append(
        "This evaluation does not constitute production readiness or automatic "
        "detector promotion. No artifact was approved, promoted, served, or "
        "modified, and the model was not retrained."
    )
    lines.append("")
    for reason in verdict["reasons"]:
        lines.append(f"- {reason}")
    lines.append("")
    lines.append("## Evaluation identity")
    lines.append("")
    lines.append(f"- evaluation id: `{report['evaluation_id']}`")
    lines.append(f"- format version: {report['evaluation_format_version']}")
    lines.append(f"- generated (UTC): {report['generated_utc']}")
    lines.append(
        f"- evaluation execution commit: `{report['code_provenance']['training_execution_commit']}`"
    )
    lines.append(
        f"- working tree dirty at evaluation: {report['code_provenance']['working_tree_dirty']}"
    )
    lines.append(
        f"- artifact source commit: {report['code_provenance']['artifact_source_commit']}"
    )
    lines.append(f"- dataset base directory: `{report['dataset_base_dir']}`")
    lines.append("")
    lines.append("## Artifact identity")
    lines.append("")
    lines.append(f"- artifact id: `{artifact['artifact_id']}`")
    lines.append(f"- promotion status: **{artifact['promotion_status']}**")
    lines.append(f"- model type: {artifact['model_type']}")
    lines.append(f"- architecture: {artifact['architecture']}")
    lines.append(f"- feature order: {artifact['feature_order']}")
    lines.append(f"- weights SHA-256: `{artifact['weights_sha256']}`")
    lines.append(f"- artifact manifest SHA-256: `{artifact['manifest_sha256']}`")
    lines.append(
        f"- approved-only validation would accept: "
        f"{artifact['approved_only_validation']['accepted']}"
    )
    lines.append(
        f"- artifact training execution commit: "
        f"`{artifact['artifact_training_execution_commit']}`"
    )
    lines.append(
        f"- artifact recorded training sources: "
        f"{len(independence['training_sources'])}"
    )
    lines.append("")
    lines.append("## Dataset identity")
    lines.append("")
    lines.append("### Evaluation dataset")
    lines.append("")
    lines.append(f"- dataset id: `{dataset['dataset_id']}`")
    lines.append(f"- manifest SHA-256: `{dataset['manifest_sha256']}`")
    lines.append(f"- corpus SHA-256: `{dataset['corpus_sha256']}`")
    lines.append(
        f"- verification: verified={dataset['verification']['verified']}, "
        f"files={dataset['verification']['checked_file_count']}, "
        f"mismatches={dataset['verification']['mismatch_count']}"
    )
    lines.append(f"- input files: {dataset['input_file_count']}")
    lines.append("")
    lines.append("### Calibration dataset")
    lines.append("")
    lines.append(f"- dataset id: `{calibration['dataset_id']}`")
    lines.append(f"- manifest SHA-256: `{calibration['manifest_sha256']}`")
    lines.append(f"- corpus SHA-256: `{calibration['corpus_sha256']}`")
    lines.append(
        f"- verification: verified={calibration['verification']['verified']}, "
        f"files={calibration['verification']['checked_file_count']}, "
        f"mismatches={calibration['verification']['mismatch_count']}"
    )
    lines.append("")
    lines.append("## Independence / leakage checks")
    lines.append("")
    lines.append(f"- invariant: {independence['invariant']}")
    lines.append(f"- status: **{independence['status']}**")
    provenance = independence.get("training_source_provenance") or {}
    if provenance:
        lines.append(
            f"- recorded training-source provenance: "
            f"**{provenance.get('category')}** ({provenance.get('detail')})"
        )
        if provenance.get("element_problems"):
            lines.append(
                f"- unusable recorded elements: {provenance['element_problems']}"
            )
    lines.append(
        f"- training source/run(s) recorded: "
        f"{independence['counts']['training_sources']}"
    )
    lines.append(
        f"- evaluation source/run(s): "
        f"{independence['counts']['evaluation_sources']} files, "
        f"{independence['counts']['evaluation_source_runs']} recorded source/run identities"
    )
    lines.append(
        f"- training vs evaluation overlap: "
        f"{independence['counts']['training_evaluation_overlap']}"
    )
    lines.append(
        f"- calibration source/run(s): "
        f"{independence['counts']['calibration_sources']} files, "
        f"{independence['counts']['calibration_source_runs']} recorded source/run identities"
    )
    lines.append(
        f"- calibration vs evaluation overlap: "
        f"{independence['counts']['calibration_evaluation_overlap']}"
    )
    lines.append(
        f"- calibration vs training overlap (expected when calibration replays "
        f"the fitting data): "
        f"{independence['counts']['training_calibration_overlap']}"
    )
    for note in independence["notes"]:
        lines.append(f"- {note}")
    lines.append("")
    lines.append(
        "- evaluation identities compared: recorded source files **and** "
        "recorded source/run identities"
    )
    lines.append(
        "- calibration identities compared: recorded source files **and** "
        "recorded source/run identities"
    )
    lines.append(
        "- recorded provenance is evidence for this check, not cryptographic "
        "proof of historical training-data usage"
    )
    lines.append("")
    lines.append("### Training source/run identities")
    lines.append("")
    for source in independence["training_sources"] or ["(none recorded)"]:
        lines.append(f"- `{source}`")
    lines.append("")
    lines.append("### Evaluation source/run identities")
    lines.append("")
    for source in independence["evaluation_sources"]:
        lines.append(f"- `{source}`")
    if independence.get("evaluation_source_runs"):
        lines.append("")
        lines.append("**Recorded source/run identities:**")
        lines.append("")
        for run in independence["evaluation_source_runs"]:
            lines.append(f"- `{run}`")
    lines.append("")
    lines.append("### Calibration source/run identities")
    lines.append("")
    for source in independence["calibration_sources"]:
        lines.append(f"- `{source}`")
    if independence.get("calibration_source_runs"):
        lines.append("")
        lines.append("**Recorded source/run identities:**")
        lines.append("")
        for run in independence["calibration_source_runs"]:
            lines.append(f"- `{run}`")
    lines.append("")
    lines.append("## Methodology")
    lines.append("")
    lines.append(f"- analysis unit: {report['configuration']['analysis_unit']}")
    if not computed:
        lines.append(f"- comparison: not computed - {comparison['reason']}")
        lines.append(
            "- no observation was loaded or scored, so no detection-quality "
            "measurement exists for this evaluation"
        )
        lines.append("")
        lines.append("## Results")
        lines.append("")
        lines.append(
            "Normal, degraded, and recovery results were not computed because the "
            "evaluation is invalid; reporting measurements here would imply a "
            "comparison that the independence rule forbids."
        )
        lines.append("")
        return _render_tail(report, lines)
    thresholds = comparison["threshold_provenance"]
    lines.append(f"- comparable rule: {comparison['methodology']}")
    lines.append(f"- baseline: {comparison['mean_vector_baseline_definition']}")
    lines.append(
        f"- threshold provenance: candidate {_fmt(thresholds['candidate']['threshold'])}, "
        f"baseline {_fmt(thresholds['mean_vector_baseline']['threshold'])}, "
        "both from the calibration dataset"
    )
    lines.append(f"- runtime policy: {runtime['methodology']}")
    lines.append(f"- runtime-policy comparability: {runtime['comparison_validity']}")
    lines.append("- no threshold was tuned, searched, or selected on the evaluation data")
    lines.append("- the evaluated weights are the supplied artifact's weights; nothing was retrained")
    lines.append("")
    lines.append("## Normal results")
    lines.append("")
    lines.append(
        f"Normal evaluation observations: {streams['candidate']['normal']['rows']} "
        f"across {streams['candidate']['normal']['sources']} independent source/run(s)."
    )
    lines.append("")
    lines.extend(_stream_table(streams["candidate"]["normal"], streams["baseline"]["normal"]))
    lines.append("")
    lines.append(
        f"- candidate false positives: {streams['candidate']['normal']['false_positives']} "
        f"({_fmt(streams['candidate']['normal']['false_positive_rate'])} false-positive rate)"
    )
    lines.append(
        f"- baseline false positives: {streams['baseline']['normal']['false_positives']} "
        f"({_fmt(streams['baseline']['normal']['false_positive_rate'])} false-positive rate)"
    )
    lines.append("")
    lines.append("## Degraded results")
    lines.append("")
    lines.append(
        f"Degraded evaluation observations: {streams['candidate']['degraded']['rows']} "
        f"across {streams['candidate']['degraded']['sources']} source/run(s)."
    )
    lines.append("")
    lines.extend(_stream_table(streams["candidate"]["degraded"], streams["baseline"]["degraded"]))
    lines.append("")
    lines.append(
        f"- candidate detections: {streams['candidate']['degraded']['detections']} "
        f"({_fmt(streams['candidate']['degraded']['detection_rate'])} detection rate)"
    )
    lines.append(
        f"- baseline detections: {streams['baseline']['degraded']['detections']} "
        f"({_fmt(streams['baseline']['degraded']['detection_rate'])} detection rate)"
    )
    lines.append("")
    lines.append("## Recovery results")
    lines.append("")
    lines.append(
        f"Recovery evaluation observations: {streams['candidate']['recovery']['rows']} "
        f"across {streams['candidate']['recovery']['sources']} source/run(s)."
    )
    lines.append("")
    lines.extend(_stream_table(streams["candidate"]["recovery"], streams["baseline"]["recovery"]))
    lines.append("")
    lines.append(
        f"- candidate detections: {streams['candidate']['recovery']['detections']} "
        f"({_fmt(streams['candidate']['recovery']['detection_rate'])} detection rate)"
    )
    lines.append(
        f"- baseline detections: {streams['baseline']['recovery']['detections']} "
        f"({_fmt(streams['baseline']['recovery']['detection_rate'])} detection rate)"
    )
    lines.append("")
    lines.append("## Baseline comparison")
    lines.append("")
    lines.append(
        "Source/run trade-off under the comparable rule: "
        f"{tradeoff['improved_source_count']} improved, "
        f"{tradeoff['regressed_source_count']} regressed, "
        f"{tradeoff['neutral_source_count']} neutral."
    )
    lines.append("")
    lines.append("| source/run | normal FP candidate | normal FP baseline | degraded detections candidate | degraded detections baseline | outcome |")
    lines.append("| --- | ---: | ---: | ---: | ---: | --- |")
    for item in tradeoff["details"]:
        lines.append(
            f"| `{item['source']}` | {item['candidate_normal_false_positives']} | "
            f"{item['baseline_normal_false_positives']} | "
            f"{item['candidate_degraded_detections']} | "
            f"{item['baseline_degraded_detections']} | {item['reason']} |"
        )
    lines.append("")
    lines.append("## Runtime-policy replay")
    lines.append("")
    lines.append(
        "Reported separately as operational measurement only: "
        f"{runtime['comparison_validity']} / {runtime['verdict']}. "
        "It never contributes to the verdict."
    )
    lines.append("")
    for phase in PHASES:
        candidate_runtime = runtime_streams["candidate"][phase]
        baseline_runtime = runtime_streams["baseline"][phase]
        lines.append(
            f"- {phase}: candidate flagged {candidate_runtime['flagged']}/"
            f"{candidate_runtime['rows']}, baseline flagged "
            f"{baseline_runtime['flagged']}/{baseline_runtime['rows']}"
        )
    lines.append("")
    lines.append(f"- {runtime['reason']}")
    lines.append("")
    return _render_tail(report, lines)


def _render_tail(report: dict[str, Any], lines: list[str]) -> str:
    """Verdict, limitations, repetition, and workload context for any outcome."""
    verdict = report["verdict"]
    lines.append("## Verdict")
    lines.append("")
    lines.append(f"- verdict: **{verdict['verdict']}**")
    lines.append(f"- basis: {verdict['basis']} (comparable view only)")
    lines.append(f"- superiority evidence: {verdict['is_superiority_evidence']}")
    lines.append(f"- rule: {verdict['rule']}")
    for key, value in verdict["checks"].items():
        lines.append(f"- {key}: {value}")
    lines.append("")
    lines.append("## Limitations")
    lines.append("")
    for item in report["limitations"]:
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## Repetition")
    lines.append("")
    lines.append(f"- {report['evaluation_repetition']['note']}")
    lines.append("")
    lines.append("## Workload context")
    lines.append("")
    lines.append(f"- {report['workload_context']['role']}")
    lines.append("")
    return "\n".join(lines) + "\n"


# --- CLI -----------------------------------------------------------------------


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--artifact-manifest",
        required=True,
        type=Path,
        help="explicit candidate artifact manifest; no default and no discovery",
    )
    parser.add_argument(
        "--weights",
        type=Path,
        default=None,
        help="optional explicit weights path (defaults to the manifest's weights_file)",
    )
    parser.add_argument(
        "--dataset-manifest",
        required=True,
        type=Path,
        help="Phase 0.22 manifest of the independent evaluation dataset",
    )
    parser.add_argument(
        "--calibration-manifest",
        required=True,
        type=Path,
        help=(
            "Phase 0.22 manifest of the calibration dataset (disjoint from the "
            "evaluation dataset); it fits the baseline and the comparable thresholds"
        ),
    )
    parser.add_argument(
        "--dataset-base-dir",
        type=Path,
        default=PROJECT_ROOT,
        help="directory the manifests' portable paths are resolved against",
    )
    parser.add_argument(
        "--evidence-dir",
        type=Path,
        default=Path("data/telemetry/training/phase-0.23"),
        help="directory for the JSON and Markdown evaluation evidence",
    )
    parser.add_argument("--code-commit", default=None)
    args = parser.parse_args(argv)

    try:
        report = evaluate_candidate(
            artifact_manifest=args.artifact_manifest,
            weights_path=args.weights,
            dataset_manifest=args.dataset_manifest,
            calibration_manifest=args.calibration_manifest,
            dataset_base_dir=args.dataset_base_dir,
            evidence_json=args.evidence_dir / "detector-evaluation.json",
            evidence_markdown=args.evidence_dir / "detector-evaluation.md",
            code_commit=(
                args.code_commit
                if args.code_commit is not None
                else read_git_commit()
            ),
            progress=lambda message: print(message, file=sys.stderr),
        )
    except training.DataError as exc:
        print(f"Phase 0.23 data error: {exc}", file=sys.stderr)
        return EXIT_DATA_ERROR
    except (EvaluationError, RuntimeError, OSError, ValueError) as exc:
        print(f"Phase 0.23 failed: {exc}", file=sys.stderr)
        return EXIT_DATA_ERROR

    verdict = report["verdict"]
    print(
        json.dumps(
            {
                "evaluation_id": report["evaluation_id"],
                "verdict": verdict["verdict"],
                "is_superiority_evidence": verdict["is_superiority_evidence"],
                "artifact_id": report["artifact"]["artifact_id"],
                "promotion_status": report["artifact"]["promotion_status"],
                "weights_sha256": report["artifact"]["weights_sha256"],
                "dataset_id": report["dataset"]["dataset_id"],
                "dataset_manifest_sha256": report["dataset"]["manifest_sha256"],
                "independence_status": report["independence"]["status"],
                "evidence_json": report["evidence_availability"]["generated_paths"]["json"],
                "evidence_markdown": report["evidence_availability"]["generated_paths"]["markdown"],
            },
            indent=2,
            sort_keys=True,
        )
    )
    return EXIT_INVALID if verdict["verdict"] == VERDICT_INVALID else EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
