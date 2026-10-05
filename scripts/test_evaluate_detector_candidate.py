"""Phase 0.23 regression coverage for independent detector evaluation.

Every test builds small deterministic fixtures (no tracked telemetry, no
committed weights) and exercises the evaluator through its public entry points:

* the explicit artifact / evaluation-manifest / calibration-manifest contract;
* fail-closed verification (dataset mutation, manifest mutation, weight
  mutation, missing or invalid inputs);
* the independence invariant and its invalid-evaluation path;
* the proof that evaluation never retrains and scores only the supplied bytes;
* candidate/baseline separation, per-source reporting, and view separation;
* promotion, provenance, and side-effect guarantees.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
import torch

from scripts import train_runtime_detector as training
from scripts.dataset_evidence import build_manifest, write_manifest
from scripts.evaluate_detector_candidate import (
    MINIMUM_INDEPENDENT_SOURCES,
    VERDICT_INCONCLUSIVE,
    VERDICT_INVALID,
    VERDICT_NO_ADVANTAGE,
    VERDICT_SUPERIORITY,
    _verdict,
    evaluate_candidate,
    main,
)
from scripts.payment_telemetry import TelemetryObservation
from services.anomaly_service import main as anomaly_main
from services.anomaly_service.artifact import sha256_file
from services.anomaly_service.model import MetricAutoencoder
from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import FEATURE_ORDER

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PINNED_CREATED = "2026-10-04T00:00:00+00:00"
#: Hex-shaped test commit so the dataset manifest contract is satisfied.
TEST_COMMIT = "0123456789abcdef0123456789abcdef01234567"
TEST_CONFIG = training.TrainConfig(epochs=3, batch_size=8, learning_rate=0.02, seed=7)


# --- fixtures ------------------------------------------------------------------


def observation(
    timestamp: str,
    phase: str = "normal",
    latency: float = 12.0,
    error_rate: float = 0.2,
) -> TelemetryObservation:
    return TelemetryObservation(
        timestamp=timestamp,
        service="payment_service",
        window_seconds=1.0,
        request_count=10,
        error_count=0,
        error_rate_pct=error_rate,
        avg_latency_ms=latency,
        avg_success_latency_ms=latency,
        avg_error_latency_ms=None,
        cpu_usage_pct=None,
        packet_loss_pct=None,
        fault_latency_ms=0.0,
        fault_error_rate_pct=0.0,
        detector_evaluated=False,
        detector_result=None,
        detector_skip_reason="detector not ready",
        experiment_phase=phase,
    )


def write_rows(path: Path, rows) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        "".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8"
    )
    return path


def build_dataset(
    root: Path,
    *,
    prefix: str,
    normals: int = 3,
    latency_base: float = 10.0,
    degraded: bool = True,
    recovery: bool = True,
    recovery_latency: float = 30.0,
) -> Path:
    """Normal source/runs named ``<prefix>-normal-N.jsonl`` plus fault windows."""
    directory = root / prefix
    for index in range(normals):
        base_latency = latency_base + index
        write_rows(
            directory / f"{prefix}-normal-{index + 1}.jsonl",
            [
                observation(
                    f"2026-10-04T{9 + index:02d}:{row:02d}+00:00",
                    latency=base_latency + row * 0.05,
                    error_rate=0.2 + row * 0.01,
                )
                for row in range(6)
            ],
        )
    if degraded:
        write_rows(
            directory / f"{prefix}-degraded.jsonl",
            [
                observation(
                    f"2026-10-04T18:00:{row:02d}+00:00",
                    phase="degraded",
                    latency=500.0,
                    error_rate=50.0,
                )
                for row in range(4)
            ],
        )
    if recovery:
        write_rows(
            directory / f"{prefix}-recovery.jsonl",
            [
                observation(
                    f"2026-10-04T19:00:{row:02d}+00:00",
                    phase="recovery",
                    latency=recovery_latency,
                    error_rate=5.0,
                )
                for row in range(4)
            ],
        )
    return directory


def build_manifest_file(root: Path, name: str, **overrides) -> dict:
    manifest = build_manifest(
        roots=[root],
        base=overrides.pop("base", root.parent),
        output=overrides.pop("output", root.parent / f"{name}.json"),
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
        **overrides,
    )
    write_manifest(root.parent / f"{name}.json", manifest)
    return manifest


def build_artifact(
    base: Path,
    calibration_manifest: dict,
    *,
    name: str = "artifact",
    training_sources: list[str] | None = None,
    zeroed: bool = False,
) -> Path:
    """Train (or construct) an explicitly draft artifact and return its manifest."""
    base_path = Path(calibration_manifest["_base"])
    paths = [base_path / entry["source"] for entry in calibration_manifest["source_files"]]
    rows = training.load_normal_rows(paths)
    normalization = DetectorNormalization.fit_normal_vectors([row.raw for row in rows])
    vectors = [normalization.transform_vector(row.raw) for row in rows]
    if zeroed:
        model = MetricAutoencoder(input_dim=len(FEATURE_ORDER))
        with torch.no_grad():
            for parameter in model.parameters():
                parameter.zero_()
    else:
        model, _ = training.train_runtime_autoencoder(vectors, TEST_CONFIG)
    sources = (
        training_sources
        if training_sources is not None
        else [str(entry["source"]) for entry in calibration_manifest["source_files"]]
    )
    artifact = training.write_draft_artifact(
        output_dir=base / name,
        model=model,
        normalization=normalization,
        artifact_id=f"ares-runtime-detector-{name}",
        corpus_digest="0" * 64,
        config=TEST_CONFIG,
        training_timestamp=PINNED_CREATED,
        corpus_sources=sources,
        code_commit=TEST_COMMIT,
    )
    return Path(artifact["manifest_path"])


def scenario(tmp_path: Path, *, holdout_normals: int = 3, **kwargs):
    """Calibration dataset, holdout dataset, and a draft artifact trained on calibration."""
    base = tmp_path
    calibration_dir = build_dataset(base, prefix="calib", normals=4, degraded=False, recovery=False)
    holdout_dir = build_dataset(base, prefix="holdout", normals=holdout_normals, **kwargs)
    calibration_manifest = build_manifest_file(calibration_dir, "calibration")
    calibration_manifest["_base"] = str(base)
    holdout_manifest = build_manifest_file(holdout_dir, "holdout")
    holdout_manifest["_base"] = str(base)
    artifact_manifest = build_artifact(base, calibration_manifest)
    return {
        "base": base,
        "calibration_manifest": Path(base / "calibration.json"),
        "holdout_manifest": Path(base / "holdout.json"),
        "artifact_manifest": artifact_manifest,
        "calibration": calibration_manifest,
        "holdout": holdout_manifest,
    }


def run_evaluation(scenario_data: dict, **overrides) -> dict:
    base = scenario_data["base"]
    kwargs = {
        "artifact_manifest": scenario_data["artifact_manifest"],
        "dataset_manifest": scenario_data["holdout_manifest"],
        "calibration_manifest": scenario_data["calibration_manifest"],
        "evidence_json": base / "evidence" / "evaluation.json",
        "evidence_markdown": base / "evidence" / "evaluation.md",
        "dataset_base_dir": base,
        "code_commit": TEST_COMMIT,
    }
    kwargs.update(overrides)
    return evaluate_candidate(**kwargs)


def evidence_paths(base: Path) -> tuple[Path, Path]:
    return base / "evidence" / "evaluation.json", base / "evidence" / "evaluation.md"


def assert_no_evidence(base: Path) -> None:
    json_path, markdown_path = evidence_paths(base)
    assert not json_path.exists()
    assert not markdown_path.exists()


# --- artifact identity ---------------------------------------------------------


def test_report_records_the_evaluated_artifact_identity(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    artifact = report["artifact"]
    manifest = json.loads(data["artifact_manifest"].read_text(encoding="utf-8"))

    assert artifact["artifact_id"] == "ares-runtime-detector-artifact"
    assert artifact["format_version"] == 1
    assert artifact["model_type"] == "metric_autoencoder"
    assert artifact["architecture"] == [2, 8, 2, 8, 2]
    assert artifact["feature_order"] == list(FEATURE_ORDER)
    assert artifact["promotion_status"] == manifest["promotion_status"] == "draft"
    assert artifact["weights_sha256"] == manifest["weights_sha256"]
    assert artifact["weights_sha256"] == sha256_file(
        data["artifact_manifest"].parent / "weights.pt"
    )
    assert artifact["manifest_sha256"] == hashlib.sha256(
        data["artifact_manifest"].read_bytes()
    ).hexdigest()
    assert artifact["integrity_verified"] is True
    assert artifact["weights_sha256_matches_manifest"] is True
    assert report["configuration"]["promotion_status_of_evaluated_artifact"] == "draft"


def test_draft_artifact_is_evaluated_but_never_treated_as_approved(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    probe = report["artifact"]["approved_only_validation"]

    assert probe["accepted"] is False
    assert probe["rejection_category"] == "unapproved_artifact"
    assert "promotion_status is 'draft'" in probe["rejection_reason"]
    # A draft artifact is evaluated, but its status can never make the verdict
    # invalid: the independence rule is what governs validity.
    assert report["verdict"]["checks"]["independence_established"] is True
    assert report["verdict"]["verdict"] != VERDICT_INVALID


# --- dataset identity ----------------------------------------------------------


def test_report_records_verified_dataset_and_calibration_identity(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)

    for key, manifest_path, manifest in (
        ("dataset", data["holdout_manifest"], data["holdout"]),
        ("calibration_dataset", data["calibration_manifest"], data["calibration"]),
    ):
        identity = report[key]
        assert identity["manifest_format_version"] == 1
        assert identity["manifest_sha256"] == hashlib.sha256(
            manifest_path.read_bytes()
        ).hexdigest()
        assert identity["dataset_id"] == manifest["dataset_id"]
        assert identity["corpus_sha256"] == manifest["corpus_sha256"]
        assert identity["verification"]["verified"] is True
        assert identity["verification"]["mismatch_count"] == 0
        assert identity["input_file_count"] == len(manifest["source_files"])

    assert report["dataset"]["input_file_count"] == 5  # 3 normal + degraded + recovery
    assert report["dataset"]["source_runs"] == sorted(data["holdout"]["source_runs"]) if isinstance(
        data["holdout"], dict
    ) and "source_runs" in data["holdout"] else report["dataset"]["source_runs"]


def test_evaluation_inputs_are_the_manifest_recorded_files(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    recorded = [entry["source"] for entry in data["holdout"]["source_files"]]

    assert [entry["source"] for entry in report["dataset"]["input_files"]] == recorded
    assert report["coverage"]["normal_sources"] == 3
    assert report["coverage"]["normal_rows"] == 18
    assert report["coverage"]["degraded_rows"] == 4
    assert report["coverage"]["recovery_rows"] == 4


# --- fail-closed verification --------------------------------------------------


def test_changed_evaluation_dataset_fails_closed(tmp_path):
    data = scenario(tmp_path)
    target = data["base"] / "holdout" / "holdout-normal-2.jsonl"
    target.write_bytes(target.read_bytes().replace(b'"avg_latency_ms":11.15', b'"avg_latency_ms":11.95'))

    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "verification failed" in str(error.value)
    assert_no_evidence(data["base"])


def test_added_evaluation_file_fails_closed(tmp_path):
    data = scenario(tmp_path)
    write_rows(
        data["base"] / "holdout" / "holdout-normal-extra.jsonl",
        [observation("2026-10-04T23:00:00+00:00", latency=11.0)],
    )
    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "verification failed" in str(error.value)
    assert_no_evidence(data["base"])


def test_mutated_manifest_identity_fails_closed(tmp_path):
    data = scenario(tmp_path)
    manifest = json.loads(data["holdout_manifest"].read_text(encoding="utf-8"))
    manifest["corpus_sha256"] = "0" * 64
    data["holdout_manifest"].write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "could not be used" in str(error.value)
    assert_no_evidence(data["base"])


def test_deleted_evaluation_file_fails_closed(tmp_path):
    data = scenario(tmp_path)
    (data["base"] / "holdout" / "holdout-normal-1.jsonl").unlink()

    with pytest.raises(training.DataError):
        run_evaluation(data)
    assert_no_evidence(data["base"])


def test_changed_weights_fail_artifact_integrity(tmp_path):
    data = scenario(tmp_path)
    weights = data["artifact_manifest"].parent / "weights.pt"
    original = torch.load(weights, map_location="cpu", weights_only=True)
    mutated = {name: tensor + 1.0 for name, tensor in original.items()}
    torch.save(mutated, weights)

    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "candidate artifact rejected" in str(error.value)
    assert "SHA-256 mismatch" in str(error.value)
    assert_no_evidence(data["base"])


def test_missing_weights_file_is_rejected(tmp_path):
    data = scenario(tmp_path)
    (data["artifact_manifest"].parent / "weights.pt").unlink()

    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "candidate artifact rejected" in str(error.value)
    assert_no_evidence(data["base"])


def test_incompatible_artifact_is_rejected(tmp_path):
    data = scenario(tmp_path)
    manifest = json.loads(data["artifact_manifest"].read_text(encoding="utf-8"))
    manifest["architecture"] = [2, 4, 1, 4, 2]
    data["artifact_manifest"].write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )

    with pytest.raises(training.DataError) as error:
        run_evaluation(data)
    assert "candidate artifact rejected" in str(error.value)
    assert_no_evidence(data["base"])


def test_missing_artifact_manifest_is_rejected(tmp_path):
    data = scenario(tmp_path)
    with pytest.raises(training.DataError):
        run_evaluation(data, artifact_manifest=data["base"] / "absent" / "manifest.json")
    assert_no_evidence(data["base"])


def test_missing_evaluation_manifest_is_rejected(tmp_path):
    data = scenario(tmp_path)
    with pytest.raises(training.DataError):
        run_evaluation(data, dataset_manifest=data["base"] / "absent.json")
    assert_no_evidence(data["base"])


def test_calibration_dataset_must_supply_normal_rows(tmp_path):
    data = scenario(tmp_path)
    degraded_only = data["base"] / "calib-degraded-only"
    write_rows(
        degraded_only / "calib-degraded.jsonl",
        [observation("2026-10-04T20:00:00+00:00", phase="degraded", latency=500.0)],
    )
    manifest = build_manifest(
        roots=[degraded_only],
        base=data["base"],
        output=data["base"] / "calib-bad.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(data["base"] / "calib-bad.json", manifest)

    with pytest.raises(training.DataError) as error:
        run_evaluation(data, calibration_manifest=data["base"] / "calib-bad.json")
    assert "records no normal observations" in str(error.value)
    assert_no_evidence(data["base"])


# --- independence --------------------------------------------------------------


def test_disjoint_sources_establish_independence(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    independence = report["independence"]

    assert independence["established"] is True
    assert independence["status"] == "established"
    assert independence["counts"]["training_sources"] == 4
    assert independence["counts"]["evaluation_sources"] == 5
    assert independence["counts"]["training_evaluation_overlap"] == 0
    assert independence["counts"]["calibration_evaluation_overlap"] == 0
    assert independence["training_evaluation_disjoint"] is True
    assert independence["evaluation_source_runs"]
    assert not independence["notes"] or all(
        "invalid" not in note for note in independence["notes"]
    )


def test_training_evaluation_overlap_marks_the_evaluation_invalid(tmp_path):
    data = scenario(tmp_path)
    overlapping = [entry["source"] for entry in data["holdout"]["source_files"]]
    artifact = build_artifact(
        data["base"], {**data["calibration"], "_base": str(data["base"])},
        name="artifact-overlap", training_sources=overlapping,
    )
    report = run_evaluation(data, artifact_manifest=artifact)

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False
    assert report["independence"]["status"] == "violated"
    assert report["independence"]["counts"]["training_evaluation_overlap"] >= 1
    assert report["verdict"]["checks"]["independence_established"] is False
    # An explicitly invalid record is written so the refusal is auditable.
    json_path, markdown_path = evidence_paths(data["base"])
    assert json_path.exists() and markdown_path.exists()


def test_artifact_without_recorded_training_sources_is_invalid(tmp_path):
    data = scenario(tmp_path)
    artifact = build_artifact(
        data["base"], {**data["calibration"], "_base": str(data["base"])},
        name="artifact-anon", training_sources=[],
    )
    report = run_evaluation(data, artifact_manifest=artifact)

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["independence"]["training_sources_recorded"] is False
    assert report["independence"]["status"] == "unestablished"


def test_calibration_evaluation_overlap_is_invalid(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data, calibration_manifest=data["holdout_manifest"])

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["independence"]["calibration_evaluation_disjoint"] is False
    assert report["independence"]["counts"]["calibration_evaluation_overlap"] >= 1


def test_ambiguous_basename_match_fails_closed(tmp_path):
    data = scenario(tmp_path)
    # Same file name, different directory: the identity cannot be proven disjoint.
    mirror = data["base"] / "mirror"
    source = data["base"] / "holdout" / "holdout-normal-1.jsonl"
    write_rows(mirror / source.name, list(observation("2026-10-04T09:00:00+00:00", latency=10.0) for _ in range(1)))
    artifact = build_artifact(
        data["base"],
        {**data["calibration"], "_base": str(data["base"])},
        name="artifact-ambiguous",
        training_sources=[f"mirror/{source.name}"],
    )
    report = run_evaluation(data, artifact_manifest=artifact)

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["independence"]["ambiguous_matches"]["training_evaluation"]
    assert any("ambiguous" in note for note in report["independence"]["notes"])


# --- no retraining, supplied weights only --------------------------------------


def test_evaluation_never_calls_the_training_path(tmp_path, monkeypatch):
    data = scenario(tmp_path)

    def forbidden(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("the evaluator must not train")

    monkeypatch.setattr(training, "train_runtime_autoencoder", forbidden)
    monkeypatch.setattr(training, "evaluate_fold", forbidden)
    monkeypatch.setattr(training, "run_pipeline", forbidden)
    monkeypatch.setattr(training, "write_draft_artifact", forbidden)
    monkeypatch.setattr("scripts.run_anomaly_experiment.train_autoencoder", forbidden)

    report = run_evaluation(data)
    assert report["artifact"]["integrity_verified"] is True
    assert report["verdict"]["verdict"] != VERDICT_INVALID


def test_scores_are_computed_from_the_supplied_weights(tmp_path):
    data = scenario(tmp_path)
    base = data["base"]
    zeroed = build_artifact(
        base, {**data["calibration"], "_base": str(base)},
        name="artifact-zeroed", zeroed=True,
    )
    report = run_evaluation(data, artifact_manifest=zeroed)

    # A zeroed model reconstructs the origin, so its calibration errors are the
    # squared normalized feature values of exactly those calibration rows.
    rows = training.load_normal_rows(
        [base / entry["source"] for entry in data["calibration"]["source_files"]]
    )
    normalization = DetectorNormalization.from_dict(
        report["artifact"]["normalization"]
    )
    errors = []
    for row in rows:
        vector = normalization.transform_vector(row.raw)
        reconstructed = training.replay_autoencoder(
            _zeroed_model(), normalization, [], [row]
        )[0]["score"]
        errors.append(reconstructed)
        assert abs(reconstructed - sum(value * value for value in vector) / 2) < 1e-6
    expected = training.training_threshold(errors)
    assert report["model_quality_comparison"]["threshold_provenance"]["candidate"][
        "threshold"
    ] == pytest.approx(expected)


def _zeroed_model() -> MetricAutoencoder:
    model = MetricAutoencoder(input_dim=len(FEATURE_ORDER))
    with torch.no_grad():
        for parameter in model.parameters():
            parameter.zero_()
    model.eval()
    return model


def test_comparable_view_scores_both_methods_in_one_normalized_space(tmp_path):
    """Regression pin for the comparable view's score space.

    A zeroed candidate reconstructs the origin, so its comparable score is the
    squared normalized feature value; the mean-vector baseline's comparable score
    is the same statistic centred on the calibration mean. Both are therefore
    O(1) for ordinary rows. The runtime-policy replay helper deliberately scores
    raw feature values against the normalized mean (the documented score-scale
    interaction); reusing it for the comparable view instead would inflate the
    baseline's comparable scores by orders of magnitude.
    """
    data = scenario(tmp_path)
    base = data["base"]
    zeroed = build_artifact(
        base, {**data["calibration"], "_base": str(base)},
        name="artifact-space", zeroed=True,
    )
    report = run_evaluation(data, artifact_manifest=zeroed)
    comparison = report["model_quality_comparison"]
    candidate = comparison["streams"]["candidate"]["normal"]["score_distribution"]
    baseline = comparison["streams"]["baseline"]["normal"]["score_distribution"]

    assert candidate["max"] < 10.0
    assert baseline["max"] < 10.0
    assert abs(candidate["mean"] - baseline["mean"]) < 0.05
    assert abs(
        comparison["streams"]["candidate"]["normal"]["flagged"]
        - comparison["streams"]["baseline"]["normal"]["flagged"]
    ) <= 1

    # The runtime-policy view is a different score space by construction.
    runtime_baseline = report["runtime_policy_replay"]["streams"]["baseline"]["normal"]
    assert runtime_baseline["score_distribution"]["max"] > 10.0


def test_evaluated_weights_are_not_modified(tmp_path):
    data = scenario(tmp_path)
    weights = data["artifact_manifest"].parent / "weights.pt"
    before = hashlib.sha256(weights.read_bytes()).hexdigest()
    run_evaluation(data)
    assert hashlib.sha256(weights.read_bytes()).hexdigest() == before


# --- candidate / baseline comparison -------------------------------------------


def test_candidate_and_baseline_metrics_are_reported_separately(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    comparison = report["model_quality_comparison"]

    assert comparison["comparison_validity"] == "valid_for_model_comparison"
    candidate_threshold = comparison["threshold_provenance"]["candidate"]["threshold"]
    baseline_threshold = comparison["threshold_provenance"]["mean_vector_baseline"][
        "threshold"
    ]
    assert candidate_threshold is not None and baseline_threshold is not None
    assert "calibration" in comparison["threshold_provenance"]["source"]
    assert comparison["threshold_provenance"]["calibration_evaluation_disjoint"] is True

    for stream in ("normal", "degraded", "recovery"):
        assert set(comparison["streams"]) == {"candidate", "baseline"}
        candidate = comparison["streams"]["candidate"][stream]
        baseline = comparison["streams"]["baseline"][stream]
        assert candidate["rows"] == baseline["rows"]
        assert "by_source" in candidate and "by_source" in baseline
    assert comparison["streams"]["candidate"]["normal"]["false_positives"] is not None
    assert comparison["streams"]["baseline"]["normal"]["false_positive_rate"] is not None
    assert comparison["streams"]["candidate"]["degraded"]["detection_rate"] is not None
    assert comparison["streams"]["candidate"]["recovery"]["detections"] is not None


def test_per_source_run_results_survive_into_evidence(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    expected_sources = {entry["source"] for entry in data["holdout"]["source_files"]}

    assert set(report["per_source_results"]) >= expected_sources
    for source in expected_sources:
        assert report["per_source_results"][source]["role"] == "evaluation"
    normal = report["model_quality_comparison"]["streams"]["candidate"]["normal"]
    assert set(normal["by_source"]) == {source for source in expected_sources if "normal" in source}
    assert normal["rows"] == sum(
        entry["rows"] for entry in normal["by_source"].values()
    )
    degraded = report["model_quality_comparison"]["streams"]["candidate"]["degraded"]
    assert set(degraded["by_source"]) == {
        source for source in expected_sources if "degraded" in source
    }
    for item in report["model_quality_comparison"]["source_tradeoff"]["details"]:
        assert item["source"] in expected_sources
    assert report["model_quality_comparison"]["source_tradeoff"]["analysis_unit"] == "source/run"


def test_thresholds_do_not_depend_on_the_evaluation_observations(tmp_path):
    data = scenario(tmp_path)
    first = run_evaluation(data, evidence_json=tmp_path / "e1.json", evidence_markdown=tmp_path / "e1.md")
    other_dir = build_dataset(tmp_path, prefix="second", normals=3, latency_base=10.0)
    build_manifest_file(other_dir, "second")
    second = run_evaluation(
        data,
        dataset_manifest=tmp_path / "second.json",
        evidence_json=tmp_path / "e2.json",
        evidence_markdown=tmp_path / "e2.md",
    )

    first_thresholds = first["model_quality_comparison"]["threshold_provenance"]
    second_thresholds = second["model_quality_comparison"]["threshold_provenance"]
    assert (
        first_thresholds["candidate"]["threshold"]
        == second_thresholds["candidate"]["threshold"]
    )
    assert (
        first_thresholds["mean_vector_baseline"]["threshold"]
        == second_thresholds["mean_vector_baseline"]["threshold"]
    )
    assert (
        first["dataset"]["dataset_id"] != second["dataset"]["dataset_id"]
    )


def test_runtime_policy_replay_is_separate_from_model_quality(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    runtime = report["runtime_policy_replay"]

    assert runtime["comparison_validity"] == "invalid_for_model_quality_comparison"
    assert runtime["verdict"] == "not_comparable_due_to_score_scale"
    assert runtime["is_superiority_evidence"] is False
    assert runtime["cold_start"] is True
    for stream in ("normal", "degraded", "recovery"):
        assert runtime["streams"]["candidate"][stream]["rows"] == (
            report["model_quality_comparison"]["streams"]["candidate"][stream]["rows"]
        )
    assert report["verdict"]["checks"]["runtime_policy_used_for_verdict"] is False
    assert report["verdict"]["checks"]["threshold_tuned_on_evaluation_data"] is False
    assert report["verdict"]["checks"]["statistical_significance_claimed"] is False


# --- verdict rules -------------------------------------------------------------


def _verdict_inputs(
    *,
    established: bool = True,
    sufficient: bool = True,
    improved: int = 0,
    regressed: int = 0,
    neutral: int = 3,
    candidate_fp: int = 0,
    baseline_fp: int = 0,
) -> dict:
    return {
        "independence": {
            "established": established,
            "status": "established" if established else "violated",
        },
        "coverage": {
            "sufficient": sufficient,
            "independent_sources": 3 if sufficient else 2,
            "deficiencies": [] if sufficient else ["insufficient coverage"],
        },
        "tradeoff": {
            "improved_source_count": improved,
            "regressed_source_count": regressed,
            "neutral_source_count": neutral,
        },
        "comparable_sections": {
            "candidate": {"normal": {"false_positives": candidate_fp}},
            "baseline": {"normal": {"false_positives": baseline_fp}},
        },
    }


def test_verdict_rule_distinguishes_all_four_outcomes():
    invalid = _verdict(**_verdict_inputs(established=False))
    assert invalid["verdict"] == VERDICT_INVALID
    assert invalid["is_superiority_evidence"] is False

    thin = _verdict(**_verdict_inputs(sufficient=False, improved=3, regressed=0))
    assert thin["verdict"] == VERDICT_INCONCLUSIVE
    assert thin["is_superiority_evidence"] is False

    none = _verdict(**_verdict_inputs(improved=0, regressed=0))
    assert none["verdict"] == VERDICT_NO_ADVANTAGE

    superior = _verdict(**_verdict_inputs(improved=3, regressed=0))
    assert superior["verdict"] == VERDICT_SUPERIORITY
    assert superior["is_superiority_evidence"] is True


def test_verdict_is_conservative_for_mixed_and_regressing_candidates():
    mixed = _verdict(**_verdict_inputs(improved=3, regressed=1))
    assert mixed["verdict"] == VERDICT_INCONCLUSIVE
    assert mixed["is_superiority_evidence"] is False

    single = _verdict(**_verdict_inputs(improved=1, regressed=0))
    assert single["verdict"] == VERDICT_INCONCLUSIVE
    assert single["is_superiority_evidence"] is False

    worse_normals = _verdict(**_verdict_inputs(improved=3, regressed=0, candidate_fp=5))
    assert worse_normals["verdict"] == VERDICT_INCONCLUSIVE
    assert worse_normals["is_superiority_evidence"] is False


def test_fixture_verdict_never_claims_superiority_without_the_rule_holding(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    verdict = report["verdict"]
    checks = verdict["checks"]

    if verdict["verdict"] == VERDICT_SUPERIORITY:
        assert checks["candidate_improved_sources"] >= 2
        assert checks["candidate_regressed_sources"] == 0
        assert checks["coverage_sufficient"] is True
        assert checks["independence_established"] is True
    else:
        assert verdict["is_superiority_evidence"] is False
    assert verdict["basis"] == "model_quality_comparison"


def test_insufficient_independent_coverage_is_inconclusive(tmp_path):
    data = scenario(tmp_path, holdout_normals=2)
    report = run_evaluation(data)

    assert report["verdict"]["verdict"] == VERDICT_INCONCLUSIVE
    assert report["verdict"]["is_superiority_evidence"] is False
    assert report["coverage"]["sufficient"] is False
    assert any(
        "independent normal source" in item
        for item in report["coverage"]["deficiencies"]
    )
    assert MINIMUM_INDEPENDENT_SOURCES == 3


# --- side effects, promotion, provenance ---------------------------------------


def test_evaluation_does_not_promote_or_modify_the_artifact(tmp_path):
    data = scenario(tmp_path)
    artifact_dir = data["artifact_manifest"].parent
    before = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(artifact_dir.iterdir())
    }

    report = run_evaluation(data)

    after = {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(artifact_dir.iterdir())
    }
    assert after == before
    assert report["artifact"]["promotion_status"] == "draft"
    assert report["artifact"]["approved_only_validation"]["accepted"] is False


def test_evaluation_does_not_ready_or_serve_the_detector(tmp_path):
    data = scenario(tmp_path)
    assert anomaly_main.detector.is_ready is False

    run_evaluation(data)

    assert anomaly_main.detector.is_ready is False
    assert anomaly_main.detector.status() == {"ready": False, "artifact": None}


def test_provenance_is_honest_and_never_invents_a_source_commit(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)

    provenance = report["code_provenance"]
    assert report["code_commit"] == TEST_COMMIT
    assert provenance["training_execution_commit"] == TEST_COMMIT
    assert provenance["artifact_source_commit"] is None
    assert provenance["working_tree_dirty"] in (True, False, None)
    assert report["artifact"]["evaluation_execution_commit"] == TEST_COMMIT
    assert report["artifact"]["artifact_source_commit"] is None
    assert (
        report["artifact"]["artifact_training_execution_commit"] == TEST_COMMIT
    )
    assert report["artifact"]["training_provenance"]["corpus_sha256"] == "0" * 64


def test_evaluation_id_is_deterministic_for_the_same_inputs(tmp_path):
    data = scenario(tmp_path)
    first = run_evaluation(data, evidence_json=tmp_path / "e1.json", evidence_markdown=tmp_path / "e1.md")
    second = run_evaluation(data, evidence_json=tmp_path / "e2.json", evidence_markdown=tmp_path / "e2.md")
    assert first["evaluation_id"] == second["evaluation_id"]


# --- evidence documents --------------------------------------------------------


def test_json_evidence_contains_the_required_contract_fields(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    written = json.loads(
        (data["base"] / "evidence" / "evaluation.json").read_text(encoding="utf-8")
    )
    assert written == report

    for key in (
        "evaluation_format_version",
        "artifact",
        "dataset",
        "calibration_dataset",
        "configuration",
        "independence",
        "model_quality_comparison",
        "runtime_policy_replay",
        "per_source_results",
        "coverage",
        "evaluation_repetition",
        "workload_context",
        "verdict",
        "limitations",
        "code_provenance",
        "generated_utc",
    ):
        assert key in written, key
    assert written["evaluation_format_version"] == 1
    assert written["phase"] == "0.23"
    assert written["limitations"]


def test_markdown_evidence_cannot_be_misread_as_certification(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    markdown = (data["base"] / "evidence" / "evaluation.md").read_text(encoding="utf-8")

    assert report["verdict"]["verdict"] in markdown
    assert "does not constitute production readiness" in markdown
    for section in (
        "## Conclusion",
        "## Evaluation identity",
        "## Artifact identity",
        "## Dataset identity",
        "## Independence / leakage checks",
        "## Methodology",
        "## Normal results",
        "## Degraded results",
        "## Recovery results",
        "## Baseline comparison",
        "## Runtime-policy replay",
        "## Verdict",
        "## Limitations",
    ):
        assert section in markdown, section
    assert "not_comparable_due_to_score_scale" in markdown


# --- CLI -----------------------------------------------------------------------


def test_cli_reports_success_and_exit_code_zero(tmp_path, capsys):
    data = scenario(tmp_path)
    code = main(
        [
            "--artifact-manifest", str(data["artifact_manifest"]),
            "--dataset-manifest", str(data["holdout_manifest"]),
            "--calibration-manifest", str(data["calibration_manifest"]),
            "--dataset-base-dir", str(data["base"]),
            "--evidence-dir", str(data["base"] / "evidence"),
            "--code-commit", TEST_COMMIT,
        ]
    )
    assert code == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["artifact_id"] == "ares-runtime-detector-artifact"
    assert payload["promotion_status"] == "draft"
    assert payload["independence_status"] == "established"
    assert payload["verdict"] in {
        VERDICT_SUPERIORITY,
        VERDICT_NO_ADVANTAGE,
        VERDICT_INCONCLUSIVE,
    }


def test_cli_exits_one_for_an_invalid_evaluation(tmp_path, capsys):
    data = scenario(tmp_path)
    overlapping = [entry["source"] for entry in data["holdout"]["source_files"]]
    artifact = build_artifact(
        data["base"], {**data["calibration"], "_base": str(data["base"])},
        name="artifact-overlap-cli", training_sources=overlapping,
    )
    code = main(
        [
            "--artifact-manifest", str(artifact),
            "--dataset-manifest", str(data["holdout_manifest"]),
            "--calibration-manifest", str(data["calibration_manifest"]),
            "--dataset-base-dir", str(data["base"]),
            "--evidence-dir", str(data["base"] / "evidence"),
        ]
    )
    assert code == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["verdict"] == VERDICT_INVALID


def test_cli_exits_two_and_writes_nothing_on_verification_failure(tmp_path, capsys):
    data = scenario(tmp_path)
    target = data["base"] / "holdout" / "holdout-normal-1.jsonl"
    target.write_bytes(target.read_bytes().replace(b"10.0", b"19.0"))

    code = main(
        [
            "--artifact-manifest", str(data["artifact_manifest"]),
            "--dataset-manifest", str(data["holdout_manifest"]),
            "--calibration-manifest", str(data["calibration_manifest"]),
            "--dataset-base-dir", str(data["base"]),
            "--evidence-dir", str(data["base"] / "evidence"),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "data error" in captured.err
    assert_no_evidence(data["base"])
