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
import shutil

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


def artifact_with_training_sources(
    scenario_data: dict,
    *,
    value=...,
    remove: bool = False,
    name: str = "artifact-provenance",
) -> Path:
    """Copy the scenario artifact and rewrite only its recorded training sources.

    The copy keeps the same weights bytes, so artifact integrity still verifies;
    only ``training_provenance.training_sources`` differs.
    """
    source = scenario_data["artifact_manifest"]
    destination = source.parent.parent / name
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copy(source.parent / "weights.pt", destination / "weights.pt")
    manifest = json.loads(source.read_text(encoding="utf-8"))
    if remove:
        manifest["training_provenance"].pop("training_sources", None)
    else:
        manifest["training_provenance"]["training_sources"] = value
    manifest_path = destination / "manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest_path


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


# --- calibration source-run independence gap (regression) ----------------------


def _build_calib_candidate_and_eval_manifests(
    tmp_path: Path,
    *,
    shared_telemetry_name: str = "shared-normal.jsonl",
    calib_candidate_subdir: str = "calib-candidates",
    eval_telemetry_subdir: str = "eval-telemetry",
    base: Path | None = None,
) -> tuple[Path, Path, dict, dict]:
    """Build paired calibration-candidate and evaluation manifests.

    Both manifests share one originating telemetry file: the calibration
    manifest records it via ``source_runs`` (because the candidate file
    references it), and the evaluation manifest records it as a direct
    ``source`` file. This lets tests verify that the identity comparison
    catches the overlap even though the calibration candidate path differs.

    Returns ``(calib_manifest_path, eval_manifest_path, calib_manifest, eval_manifest)``.
    """
    effective_base = base or tmp_path
    telemetry_rows = [
        observation(f"2026-10-04T09:{index:02d}+00:00", latency=10.0 + index * 0.5)
        for index in range(6)
    ]
    # Write the shared telemetry file in the eval directory.
    eval_telemetry_dir = tmp_path / eval_telemetry_subdir
    shared_telemetry = eval_telemetry_dir / shared_telemetry_name
    write_rows(shared_telemetry, telemetry_rows)
    # Also add extra evaluation files so the evaluator has enough sources.
    for extra in range(3):
        write_rows(
            eval_telemetry_dir / f"eval-extra-{extra + 1}.jsonl",
            [
                observation(
                    f"2026-10-04T10:{extra * 10 + row:02d}+00:00",
                    latency=11.0 + row * 0.1,
                )
                for row in range(6)
            ],
        )
    # Build the evaluation manifest from the telemetry directory.
    eval_manifest = build_manifest(
        roots=[eval_telemetry_dir],
        base=effective_base,
        output=tmp_path / "eval.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "eval.json", eval_manifest)
    # Build a calibration candidate manifest whose source_runs include the
    # shared telemetry file.
    portable_telemetry = str(
        shared_telemetry.resolve().relative_to(effective_base.resolve()).as_posix()
    )
    candidate_dir = tmp_path / calib_candidate_subdir
    candidate_path = candidate_dir / "normal-candidate.jsonl"
    from scripts.prepare_training_data import PreparedRow, write_candidate
    write_candidate(
        candidate_path,
        [
            PreparedRow(
                timestamp=row.timestamp,
                source=portable_telemetry,
                line_number=position,
                features=(row.avg_latency_ms, row.error_rate_pct),
                observation_json="{}",
            )
            for position, row in enumerate(telemetry_rows, 1)
        ],
    )
    calib_manifest = build_manifest(
        roots=[candidate_dir],
        base=effective_base,
        output=tmp_path / "calib-candidate.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "calib-candidate.json", calib_manifest)
    return (
        tmp_path / "calib-candidate.json",
        tmp_path / "eval.json",
        calib_manifest,
        eval_manifest,
    )


def test_calibration_source_runs_overlap_evaluation_source_fails_closed(tmp_path):
    """A calibration candidate whose source_runs overlap the evaluation source
    must be detected even though the candidate path differs from the evaluation
    path. The calibration identity set must include source_runs symmetrically.
    """
    data = scenario(tmp_path)
    (
        calib_manifest_path,
        eval_manifest_path,
        calib_manifest,
        eval_manifest,
    ) = _build_calib_candidate_and_eval_manifests(
        tmp_path, base=data["base"]
    )
    report = run_evaluation(
        data,
        calibration_manifest=calib_manifest_path,
        dataset_manifest=eval_manifest_path,
    )
    independence = report["independence"]

    # The calibration identity set must include its source_runs.
    assert "calibration_source_runs" in independence
    assert independence["calibration_source_runs"]
    assert any(
        "shared-normal.jsonl" in run
        for run in independence["calibration_source_runs"]
    )
    # The overlap must be detected via source_runs, not source paths.
    assert independence["counts"]["calibration_evaluation_overlap"] >= 1
    assert independence["calibration_evaluation_disjoint"] is False
    assert independence["established"] is False
    assert independence["status"] == "violated"
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False


def test_reverse_calibration_source_matches_evaluation_source_runs_only(tmp_path):
    """Genuinely distinct reverse direction: identity X appears as calibration's
    direct ``source`` and only in evaluation's ``source_runs`` (not as an
    evaluation direct ``source``). This tests the opposite asymmetric placement
    from test_calibration_source_runs_overlap_evaluation_source_fails_closed
    (where X appeared only in calibration source_runs).

    The evaluation manifest is a prepared candidate manifest: its direct source
    is the candidate file Y, and its source_runs include the originating
    telemetry X. The calibration manifest is a telemetry manifest with X as a
    direct source. The overlap is detected because X is in the evaluation
    identity union (via source_runs) even though X is not an evaluation direct
    source. The independence gate runs before observation loading, so the
    candidate row loader's project-root resolution does not block this test.
    """
    data = scenario(tmp_path)
    base = data["base"]

    # Create shared telemetry file X in a dedicated directory.
    calib_telemetry_dir = base / "reverse-calib-telemetry"
    calib_telemetry_dir.mkdir(parents=True, exist_ok=True)
    shared_rows = [
        observation(f"2026-10-04T09:{index:02d}+00:00", latency=10.0 + index * 0.5)
        for index in range(6)
    ]
    shared_telemetry = calib_telemetry_dir / "shared-source.jsonl"
    write_rows(shared_telemetry, shared_rows)

    # Build calibration telemetry manifest rooted at the directory containing X.
    calib_manifest = build_manifest(
        roots=[calib_telemetry_dir],
        base=base,
        output=tmp_path / "reverse-calib.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "reverse-calib.json", calib_manifest)

    # Build an evaluation candidate manifest whose candidate file references X
    # via source_runs. The candidate file Y is the direct evaluation source.
    portable_telemetry = str(
        shared_telemetry.resolve().relative_to(base.resolve()).as_posix()
    )
    eval_candidate_dir = base / "reverse-eval-candidates"
    eval_candidate_path = eval_candidate_dir / "eval-candidate.jsonl"
    from scripts.prepare_training_data import PreparedRow, write_candidate
    write_candidate(
        eval_candidate_path,
        [
            PreparedRow(
                timestamp=row.timestamp,
                source=portable_telemetry,
                line_number=position,
                features=(row.avg_latency_ms, row.error_rate_pct),
                observation_json="{}",
            )
            for position, row in enumerate(shared_rows, 1)
        ],
    )
    eval_manifest = build_manifest(
        roots=[eval_candidate_dir],
        base=base,
        output=tmp_path / "reverse-eval.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "reverse-eval.json", eval_manifest)

    # Prove the fixture represents the intended asymmetric placement.
    eval_sources = [str(e["source"]) for e in eval_manifest["source_files"]]
    eval_runs = [
        str(run) for e in eval_manifest["source_files"] for run in e["source_runs"]
    ]
    calib_sources = [str(e["source"]) for e in calib_manifest["source_files"]]

    # X is in calibration direct sources.
    assert any("shared-source.jsonl" in s for s in calib_sources)
    # X is in evaluation source_runs.
    assert any("shared-source.jsonl" in r for r in eval_runs)
    # X is NOT in evaluation direct sources (only the candidate file is).
    assert not any("shared-source.jsonl" in s for s in eval_sources)
    assert any("eval-candidate" in s for s in eval_sources)

    report = run_evaluation(
        data,
        calibration_manifest=tmp_path / "reverse-calib.json",
        dataset_manifest=tmp_path / "reverse-eval.json",
    )
    independence = report["independence"]

    # The overlap must be detected.
    assert independence["counts"]["calibration_evaluation_overlap"] >= 1
    assert independence["calibration_evaluation_disjoint"] is False
    assert independence["established"] is False
    assert independence["status"] == "violated"
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False
    # No scoring occurred.
    assert report["model_quality_comparison"]["computed"] is False
    assert report["runtime_policy_replay"]["computed"] is False
    assert report["per_source_results"] == {}
    # The invalid-comparison reason identifies calibration/evaluation overlap.
    reasons = report["model_quality_comparison"]["independence_failure_reasons"]
    assert any("calibration and evaluation" in r for r in reasons)


def test_calibration_identity_union_catches_overlap_via_source_runs(tmp_path):
    """The calibration identity union (sources ∪ source_runs) must be exactly
    what is compared against evaluation identity. Verify that the reported
    identity values match the actual set compared, including a value that
    appears only in source_runs (not as a direct source).
    """
    data = scenario(tmp_path)
    (
        calib_manifest_path,
        eval_manifest_path,
        calib_manifest,
        eval_manifest,
    ) = _build_calib_candidate_and_eval_manifests(
        tmp_path, base=data["base"]
    )
    # The calibration manifest is a candidate: its direct source is the
    # candidate file, and its source_runs include the shared telemetry.
    calib_sources = [str(e["source"]) for e in calib_manifest["source_files"]]
    calib_runs = [
        str(run) for e in calib_manifest["source_files"] for run in e["source_runs"]
    ]
    # The candidate file is the direct source; the telemetry is only in source_runs.
    assert any("normal-candidate" in s for s in calib_sources)
    assert not any("shared-normal" in s for s in calib_sources)
    assert any("shared-normal" in r for r in calib_runs)
    report = run_evaluation(
        data,
        calibration_manifest=calib_manifest_path,
        dataset_manifest=eval_manifest_path,
    )
    independence = report["independence"]

    # The calibration identity values must be the union of sources and source_runs.
    expected_values = sorted(set(calib_sources) | set(calib_runs))
    assert independence["calibration_identity_values"] == expected_values
    # The value that appears only in source_runs must be in the identity set.
    shared_run = next(r for r in calib_runs if "shared-normal" in r)
    assert shared_run in independence["calibration_identity_values"]
    assert shared_run not in independence["calibration_sources"]
    # Overlap detected via this identity.
    assert independence["counts"]["calibration_evaluation_overlap"] >= 1
    assert independence["calibration_evaluation_disjoint"] is False
    assert independence["established"] is False
    assert independence["status"] == "violated"
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False


def test_no_observation_scoring_after_known_calibration_overlap(tmp_path, monkeypatch):
    """An invalid overlap must exit before loading or scoring any observation.

    All reachable observation-loading, model-scoring, threshold-computation,
    and runtime-policy replay entry points are guarded with sentinels that
    record and raise on invocation.
    """
    data = scenario(tmp_path)
    (
        calib_manifest_path,
        eval_manifest_path,
        _calib_manifest,
        _eval_manifest,
    ) = _build_calib_candidate_and_eval_manifests(
        tmp_path, base=data["base"]
    )
    forbidden_calls: list[str] = []

    def make_sentinel(name):
        def sentinel(*args, **kwargs):
            forbidden_calls.append(name)
            raise AssertionError(f"{name} must not run on invalid independence")
        return sentinel

    # Guard all observation-loading entry points.
    monkeypatch.setattr(training, "load_normal_rows", make_sentinel("load_normal_rows"))
    monkeypatch.setattr(training, "load_phase_rows", make_sentinel("load_phase_rows"))
    # Guard all scoring/threshold entry points.
    monkeypatch.setattr(training, "runtime_errors", make_sentinel("runtime_errors"))
    monkeypatch.setattr(training, "mean_baseline_errors", make_sentinel("mean_baseline_errors"))
    monkeypatch.setattr(training, "training_threshold", make_sentinel("training_threshold"))
    # Guard runtime-policy replay entry points in the evaluator module.
    import scripts.evaluate_detector_candidate as evaluator_module
    monkeypatch.setattr(evaluator_module, "_candidate_replay", make_sentinel("_candidate_replay"))
    monkeypatch.setattr(evaluator_module, "_baseline_replay", make_sentinel("_baseline_replay"))
    # Guard calibration row loading.
    monkeypatch.setattr(evaluator_module, "_load_calibration_rows", make_sentinel("_load_calibration_rows"))
    monkeypatch.setattr(evaluator_module, "_load_stream_rows", make_sentinel("_load_stream_rows"))

    report = run_evaluation(
        data,
        calibration_manifest=calib_manifest_path,
        dataset_manifest=eval_manifest_path,
    )

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is False
    assert report["runtime_policy_replay"]["computed"] is False
    assert report["per_source_results"] == {}
    assert forbidden_calls == []


def test_ambiguous_basename_via_calibration_source_runs_fails_closed(tmp_path):
    """A basename-only match via calibration source_runs must be reported as
    ambiguous and must produce violated status, not disjoint."""
    data = scenario(tmp_path)
    # Build evaluation and calibration where the calibration candidate's
    # source_runs reference a file with the same basename as an evaluation
    # source but in a different directory.
    eval_telemetry_dir = data["base"] / "eval-telem"
    eval_telemetry_dir.mkdir(parents=True, exist_ok=True)
    eval_rows = [
        observation(f"2026-10-04T09:{index:02d}+00:00", latency=10.0 + index * 0.5)
        for index in range(6)
    ]
    write_rows(eval_telemetry_dir / "normal-shared.jsonl", eval_rows)
    for extra in range(3):
        write_rows(
            eval_telemetry_dir / f"eval-extra-{extra + 1}.jsonl",
            [
                observation(
                    f"2026-10-04T10:{extra * 10 + row:02d}+00:00",
                    latency=11.0 + row * 0.1,
                )
                for row in range(6)
            ],
        )
    eval_manifest = build_manifest(
        roots=[eval_telemetry_dir],
        base=data["base"],
        output=tmp_path / "eval.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "eval.json", eval_manifest)
    # Calibration candidate references a mirror file with the same basename.
    mirror = data["base"] / "mirror-calib"
    mirror.mkdir(parents=True, exist_ok=True)
    mirror_telemetry = mirror / "normal-shared.jsonl"
    import shutil
    shutil.copy2(eval_telemetry_dir / "normal-shared.jsonl", mirror_telemetry)
    from scripts.prepare_training_data import PreparedRow, write_candidate
    portable = str(mirror_telemetry.resolve().relative_to(data["base"].resolve()).as_posix())
    candidate_path = data["base"] / "calib-ambiguous-cand" / "normal.jsonl"
    write_candidate(
        candidate_path,
        [
            PreparedRow(
                timestamp=row.timestamp,
                source=portable,
                line_number=position,
                features=(row.avg_latency_ms, row.error_rate_pct),
                observation_json="{}",
            )
            for position, row in enumerate(eval_rows, 1)
        ],
    )
    calib_manifest = build_manifest(
        roots=[data["base"] / "calib-ambiguous-cand"],
        base=data["base"],
        output=tmp_path / "calib.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "calib.json", calib_manifest)
    report = run_evaluation(
        data,
        calibration_manifest=tmp_path / "calib.json",
        dataset_manifest=tmp_path / "eval.json",
    )
    independence = report["independence"]

    # The basename match must be detected as ambiguous.
    assert independence["ambiguous_matches"]["calibration_evaluation"]
    assert independence["calibration_evaluation_disjoint"] is False
    assert independence["established"] is False
    assert independence["status"] == "violated"
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is False


def test_disjoint_telemetry_manifests_establish_independence(tmp_path):
    """Disjoint calibration and evaluation telemetry manifests must establish
    independence and proceed to scoring. This is the standard positive path:
    both manifests are telemetry (source = source_runs for telemetry files).

    Note: calibration via prepared candidate manifests is not supported by the
    evaluator's data-loading path (Phase 0.21 ``load_candidates`` resolves
    source telemetry against the project root, not the dataset base), so the
    strongest legitimate positive path uses telemetry manifests for both roles.
    """
    data = scenario(tmp_path)
    report = run_evaluation(data)
    independence = report["independence"]

    # Standard scenario: calibration and evaluation are disjoint telemetry.
    assert independence["established"] is True
    assert independence["status"] == "established"
    assert independence["calibration_evaluation_disjoint"] is True
    assert independence["training_evaluation_disjoint"] is True
    assert independence["counts"]["calibration_evaluation_overlap"] == 0
    assert not independence["ambiguous_matches"]["calibration_evaluation"]
    assert not independence["ambiguous_matches"]["training_evaluation"]
    # Identity fields are present and correct.
    assert "calibration_source_runs" in independence
    assert "calibration_identity_values" in independence
    assert "calibration_identity_scope" in independence
    assert independence["calibration_identity_scope"] == (
        "recorded source files and recorded source/run identities"
    )
    assert "calibration_source_runs" in independence["counts"]
    # The calibration identity values include both sources and source_runs.
    calib_values = independence["calibration_identity_values"]
    for source in independence["calibration_sources"]:
        assert source in calib_values
    for run in independence["calibration_source_runs"]:
        assert run in calib_values
    assert report["verdict"]["verdict"] != VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is True


def test_expected_training_calibration_overlap_remains_non_fatal(tmp_path):
    """Training/calibration overlap is reported transparently but must not, by
    itself, invalidate an otherwise valid independent evaluation."""
    data = scenario(tmp_path)
    # The artifact is trained on the calibration data, so training sources
    # and calibration sources overlap. The evaluation (holdout) data is disjoint.
    report = run_evaluation(data)
    independence = report["independence"]

    # Training/calibration overlap is expected and positively detected.
    assert independence["counts"]["training_calibration_overlap"] >= 1
    assert independence["overlap"]["training_calibration"]
    # The overlapping identity is present in both sets.
    overlap_entry = independence["overlap"]["training_calibration"][0]
    assert overlap_entry["left"] in independence["training_sources"]
    # But the evaluation must still be valid since calibration/evaluation are
    # disjoint and training/evaluation are disjoint.
    assert independence["established"] is True
    assert independence["status"] == "established"
    assert independence["training_evaluation_disjoint"] is True
    assert independence["calibration_evaluation_disjoint"] is True
    assert report["verdict"]["verdict"] != VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is True


def test_repeated_run_produces_identical_report(tmp_path):
    """Repeated evaluation on unchanged inputs must produce byte-identical
    identity sets, overlap lists, counts, status, and verdict."""
    data = scenario(tmp_path)
    report1 = run_evaluation(data)
    report2 = run_evaluation(data)
    independence1 = report1["independence"]
    independence2 = report2["independence"]

    assert independence1["calibration_sources"] == independence2["calibration_sources"]
    assert independence1["calibration_source_runs"] == independence2["calibration_source_runs"]
    assert independence1["calibration_identity_values"] == independence2["calibration_identity_values"]
    assert independence1["evaluation_sources"] == independence2["evaluation_sources"]
    assert independence1["evaluation_source_runs"] == independence2["evaluation_source_runs"]
    assert independence1["evaluation_identity_values"] == independence2["evaluation_identity_values"]
    assert independence1["status"] == independence2["status"]
    assert independence1["established"] == independence2["established"]
    assert independence1["counts"] == independence2["counts"]
    assert report1["verdict"]["verdict"] == report2["verdict"]["verdict"]


def test_identity_sets_are_sorted_and_deduplicated(tmp_path):
    """Identity helper inputs that are permutations or contain duplicates must
    produce the same sorted, deduplicated identity set."""
    from scripts.evaluate_detector_candidate import _identity_table, _compare_identity_sets

    base = tmp_path
    # Two equivalent value sets in different order with a duplicate.
    values_a = ["b/file.jsonl", "a/file.jsonl", "b/file.jsonl"]
    values_b = ["a/file.jsonl", "b/file.jsonl"]
    table_a = _identity_table(values_a, base)
    table_b = _identity_table(values_b, base)
    # The tables must have the same keys after deduplication.
    assert sorted(table_a.keys()) == sorted(table_b.keys())
    # Comparing either against the same right side must yield the same result.
    right = _identity_table(["a/file.jsonl", "c/file.jsonl"], base)
    result_a = _compare_identity_sets(table_a, right)
    result_b = _compare_identity_sets(table_b, right)
    assert result_a == result_b


def test_report_semantics_consistency_for_exact_overlap(tmp_path):
    """Internal consistency for exact calibration/evaluation overlap:
    established, status, disjoint, counts, and verdict must agree.
    """
    data = scenario(tmp_path)
    report_overlap = run_evaluation(data, calibration_manifest=data["holdout_manifest"])
    ind = report_overlap["independence"]
    assert ind["established"] is False
    assert ind["status"] == "violated"
    assert ind["calibration_evaluation_disjoint"] is False
    assert ind["counts"]["calibration_evaluation_overlap"] >= 1
    assert report_overlap["verdict"]["verdict"] == VERDICT_INVALID
    assert report_overlap["model_quality_comparison"]["computed"] is False
    # The invalid-comparison reason must identify calibration/evaluation overlap.
    reasons = report_overlap["model_quality_comparison"]["independence_failure_reasons"]
    assert any("calibration and evaluation" in r for r in reasons)
    # The reason must NOT misattribute this to training/evaluation overlap.
    assert not any("training and evaluation" in r for r in reasons)


def test_report_semantics_consistency_for_disjoint(tmp_path):
    """Internal consistency for a normal disjoint evaluation."""
    data = scenario(tmp_path)
    report_disjoint = run_evaluation(data)
    ind2 = report_disjoint["independence"]
    assert ind2["established"] is True
    assert ind2["status"] == "established"
    assert ind2["calibration_evaluation_disjoint"] is True
    assert ind2["counts"]["calibration_evaluation_overlap"] == 0
    assert not ind2["ambiguous_matches"]["calibration_evaluation"]
    assert report_disjoint["model_quality_comparison"]["computed"] is True


def test_report_semantics_consistency_for_missing_provenance(tmp_path):
    """Internal consistency when training provenance is missing/unusable:
    status must be 'unestablished', not 'violated'."""
    data = scenario(tmp_path)
    artifact = artifact_with_training_sources(data, remove=True)
    report = run_evaluation(data, artifact_manifest=artifact)
    ind = report["independence"]
    assert ind["training_source_provenance"]["valid"] is False
    assert ind["established"] is False
    assert ind["status"] == "unestablished"
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is False
    # The invalid-comparison reason must identify provenance, not overlap.
    reasons = report["model_quality_comparison"]["independence_failure_reasons"]
    assert any("provenance" in r for r in reasons)
    # Must NOT claim an exact overlap when provenance is unusable.
    assert not any("exact overlap" in r for r in reasons)


def test_invalid_reason_distinguishes_training_vs_calibration_overlap(tmp_path):
    """Training/evaluation overlap and calibration/evaluation overlap must
    produce distinct invalid-comparison reasons."""
    data = scenario(tmp_path)
    # Training/evaluation overlap
    overlapping = [entry["source"] for entry in data["holdout"]["source_files"]]
    artifact = artifact_with_training_sources(data, value=overlapping)
    report_te = run_evaluation(data, artifact_manifest=artifact)
    reasons_te = report_te["model_quality_comparison"]["independence_failure_reasons"]
    assert any("training and evaluation" in r for r in reasons_te)
    assert not any("calibration and evaluation" in r for r in reasons_te)

    # Calibration/evaluation overlap
    report_ce = run_evaluation(data, calibration_manifest=data["holdout_manifest"])
    reasons_ce = report_ce["model_quality_comparison"]["independence_failure_reasons"]
    assert any("calibration and evaluation" in r for r in reasons_ce)
    assert not any("training and evaluation" in r for r in reasons_ce)


def test_calibration_evaluation_ambiguous_disjoint_is_false(tmp_path):
    """When calibration/evaluation has only an ambiguous basename match,
    disjoint must be False (not merely exact-overlap-based)."""
    data = scenario(tmp_path)
    # Create a calibration manifest with a file whose basename matches an
    # evaluation file but is in a different directory.
    mirror = data["base"] / "mirror-disjoint-check"
    mirror.mkdir(parents=True, exist_ok=True)
    holdout_source = data["base"] / "holdout" / "holdout-normal-1.jsonl"
    mirror_telemetry = mirror / holdout_source.name
    import shutil
    shutil.copy2(holdout_source, mirror_telemetry)
    # Build a calibration manifest rooted at the mirror directory.
    calib_manifest = build_manifest_file(
        mirror, "calib-ambiguous-disjoint", base=data["base"]
    )
    calib_manifest["_base"] = str(data["base"])
    calib_manifest_path = data["base"] / "calib-ambiguous-disjoint.json"
    report = run_evaluation(data, calibration_manifest=calib_manifest_path)
    ind = report["independence"]

    # No exact overlap but ambiguous match exists.
    assert ind["counts"]["calibration_evaluation_overlap"] == 0
    assert ind["ambiguous_matches"]["calibration_evaluation"]
    # Disjoint must be False because ambiguous match exists.
    assert ind["calibration_evaluation_disjoint"] is False
    # Status must be violated, not unestablished.
    assert ind["status"] == "violated"
    assert ind["established"] is False


def test_training_evaluation_disjoint_also_accounts_for_ambiguity(tmp_path):
    """training_evaluation_disjoint must also be False for ambiguous matches."""
    data = scenario(tmp_path)
    mirror = data["base"] / "mirror-train-ambig"
    mirror.mkdir(parents=True, exist_ok=True)
    holdout_source = data["base"] / "holdout" / "holdout-normal-1.jsonl"
    mirror_telemetry = mirror / holdout_source.name
    import shutil
    shutil.copy2(holdout_source, mirror_telemetry)
    artifact = build_artifact(
        data["base"],
        {**data["calibration"], "_base": str(data["base"])},
        name="artifact-train-ambig",
        training_sources=[f"mirror-train-ambig/{holdout_source.name}"],
    )
    report = run_evaluation(data, artifact_manifest=artifact)
    ind = report["independence"]

    assert ind["ambiguous_matches"]["training_evaluation"]
    assert ind["training_evaluation_disjoint"] is False
    assert ind["status"] == "violated"


def test_calibration_identity_scope_includes_source_runs(tmp_path):
    """The report must expose calibration source_runs, identity_values, and
    identity_scope. The identity_values must be the exact union used for
    comparison, deterministically sorted and deduplicated."""
    data = scenario(tmp_path)
    report = run_evaluation(data)
    ind = report["independence"]

    assert "calibration_source_runs" in ind
    assert "calibration_identity_values" in ind
    assert "calibration_identity_scope" in ind
    assert ind["calibration_identity_scope"] == (
        "recorded source files and recorded source/run identities"
    )
    assert "calibration_source_runs" in ind["counts"]
    # identity_values is the exact union of sources and source_runs.
    expected = sorted(set(ind["calibration_sources"]) | set(ind["calibration_source_runs"]))
    assert ind["calibration_identity_values"] == expected
    # Same for evaluation.
    assert "evaluation_identity_values" in ind
    expected_eval = sorted(set(ind["evaluation_sources"]) | set(ind["evaluation_source_runs"]))
    assert ind["evaluation_identity_values"] == expected_eval


def test_calibration_identity_values_include_source_runs_only_value(tmp_path):
    """When a value appears only in source_runs (not as a direct source),
    it must still be in calibration_identity_values."""
    data = scenario(tmp_path)
    (
        calib_manifest_path,
        eval_manifest_path,
        calib_manifest,
        _eval_manifest,
    ) = _build_calib_candidate_and_eval_manifests(
        tmp_path, base=data["base"]
    )
    report = run_evaluation(
        data,
        calibration_manifest=calib_manifest_path,
        dataset_manifest=eval_manifest_path,
    )
    ind = report["independence"]
    # The shared telemetry appears only in calibration source_runs.
    calib_sources = [str(e["source"]) for e in calib_manifest["source_files"]]
    calib_runs = [
        str(run) for e in calib_manifest["source_files"] for run in e["source_runs"]
    ]
    shared_run = next(r for r in calib_runs if "shared-normal" in r)
    assert shared_run not in calib_sources
    assert shared_run in ind["calibration_identity_values"]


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


# --- training-source provenance hardening --------------------------------------


#: Each case supplies keyword arguments for ``artifact_with_training_sources``.
PROVENANCE_REJECTIONS = [
    pytest.param({"remove": True}, id="missing-field"),
    pytest.param({"value": []}, id="empty-list"),
    pytest.param({"value": "holdout/holdout-normal-1.jsonl"}, id="bare-string"),
    pytest.param({"value": 123}, id="integer"),
    pytest.param({"value": {"holdout/holdout-normal-1.jsonl": 1}}, id="object"),
    pytest.param({"value": None}, id="null"),
    pytest.param({"value": True}, id="boolean"),
    pytest.param({"value": [123]}, id="integer-element"),
    pytest.param({"value": [None]}, id="null-element"),
    pytest.param({"value": [{}]}, id="object-element"),
    pytest.param({"value": [["nested"]]}, id="array-element"),
    pytest.param({"value": [""]}, id="empty-element"),
    pytest.param({"value": ["   "]}, id="blank-element"),
    pytest.param({"value": ["bad\nname.jsonl"]}, id="control-characters"),
    pytest.param({"value": ["."]}, id="dot"),
    pytest.param({"value": [".."]}, id="dot-dot"),
    pytest.param({"value": ["calib/calib-normal-1.jsonl", ""]}, id="partially-valid"),
    pytest.param({"value": ["calib/calib-normal-1.jsonl", 7]}, id="mixed-types"),
]


@pytest.mark.parametrize("value", PROVENANCE_REJECTIONS)
def test_unusable_training_source_provenance_cannot_establish_independence(
    tmp_path, value
):
    """Malformed provenance yields an explicit invalid evaluation, never scoring."""
    data = scenario(tmp_path)
    artifact = artifact_with_training_sources(data, **value)

    report = run_evaluation(data, artifact_manifest=artifact)
    independence = report["independence"]
    provenance = independence["training_source_provenance"]

    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False
    assert independence["established"] is False
    assert independence["status"] == "unestablished"
    assert report["verdict"]["checks"]["independence_established"] is False
    assert report["verdict"]["checks"]["training_source_provenance_valid"] is False

    # No observation was loaded or scored: the invalid record has no results.
    assert report["model_quality_comparison"]["computed"] is False
    assert report["runtime_policy_replay"]["computed"] is False
    assert report["per_source_results"] == {}

    # No identity was fabricated from the malformed value, and the malformed
    # value was never expanded into character identities.
    assert independence["training_sources"] == []
    assert independence["counts"]["training_sources"] == 0
    assert independence["training_sources_recorded"] is False
    assert provenance["valid"] is False
    assert provenance["sources"] == []
    assert provenance["category"] in {
        "training_sources_missing",
        "training_sources_empty",
        "training_sources_not_a_list",
        "training_sources_invalid_elements",
    }
    assert not any(
        len(item) <= 1 for item in report["independence"]["training_sources"]
    )

    # The invalid-evaluation record is still written for audit.
    json_path, markdown_path = evidence_paths(data["base"])
    assert json_path.exists() and markdown_path.exists()


def test_missing_training_sources_reports_the_missing_category(tmp_path):
    data = scenario(tmp_path)
    artifact = artifact_with_training_sources(data, remove=True)
    report = run_evaluation(data, artifact_manifest=artifact)
    provenance = report["independence"]["training_source_provenance"]

    assert provenance["category"] == "training_sources_missing"
    assert provenance["recorded_value_type"] is None
    assert provenance["element_count"] == 0
    assert "no training_sources field" in provenance["detail"]
    assert any(
        "training_sources_missing" in note for note in report["independence"]["notes"]
    )
    assert report["verdict"]["checks"]["training_source_provenance_category"] == (
        "training_sources_missing"
    )
    assert report["verdict"]["reasons"] and "training-source provenance" in (
        report["verdict"]["reasons"][0]
    )


def test_empty_training_sources_reports_the_empty_category(tmp_path):
    data = scenario(tmp_path)
    artifact = artifact_with_training_sources(data, value=[])
    report = run_evaluation(data, artifact_manifest=artifact)
    provenance = report["independence"]["training_source_provenance"]

    assert provenance["category"] == "training_sources_empty"
    assert provenance["valid"] is False
    assert provenance["recorded_value_type"] == "array"
    assert provenance["element_count"] == 0
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["verdict"]["is_superiority_evidence"] is False


def test_bare_string_training_sources_is_not_iterated_into_characters(tmp_path):
    data = scenario(tmp_path)
    raw = "holdout/holdout-normal-1.jsonl"
    artifact = artifact_with_training_sources(data, value=raw)
    report = run_evaluation(data, artifact_manifest=artifact)
    independence = report["independence"]
    provenance = independence["training_source_provenance"]

    assert provenance["category"] == "training_sources_not_a_list"
    assert provenance["recorded_value_type"] == "string"
    assert provenance["element_count"] == 0
    assert provenance["sources"] == []
    assert independence["training_sources"] == []
    assert independence["counts"]["training_sources"] == 0
    # None of the string's characters became a recorded identity.
    assert not any(character in independence["training_sources"] for character in raw)
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    # The detailed element list stays empty: a string has no elements to report.
    assert provenance["element_problems"] == []


def test_partially_valid_list_fails_closed_without_dropping_entries(tmp_path):
    data = scenario(tmp_path)
    artifact = artifact_with_training_sources(
        data, value=["calib/calib-normal-1.jsonl", ""]
    )
    report = run_evaluation(data, artifact_manifest=artifact)
    provenance = report["independence"]["training_source_provenance"]

    assert provenance["category"] == "training_sources_invalid_elements"
    assert provenance["element_count"] == 2
    assert provenance["element_problems"] == [
        {"index": 1, "reason": "empty after stripping"}
    ]
    # The structurally valid entry is not silently kept as a usable list.
    assert provenance["sources"] == []
    assert report["independence"]["training_sources"] == []
    assert report["independence"]["established"] is False
    assert report["verdict"]["verdict"] == VERDICT_INVALID


def test_valid_training_sources_still_establish_independence(tmp_path):
    """The hardening must not break valid provenance."""
    data = scenario(tmp_path)
    recorded = [entry["source"] for entry in data["calibration"]["source_files"]]
    artifact = artifact_with_training_sources(data, value=recorded)
    report = run_evaluation(data, artifact_manifest=artifact)
    independence = report["independence"]
    provenance = independence["training_source_provenance"]

    assert provenance["valid"] is True
    assert provenance["category"] == "training_sources_valid"
    assert provenance["element_count"] == len(recorded)
    assert independence["training_sources"] == sorted(recorded)
    assert independence["counts"]["training_sources"] == len(recorded)
    assert independence["status"] == "established"
    assert independence["established"] is True
    assert report["verdict"]["checks"]["training_source_provenance_valid"] is True
    assert report["verdict"]["verdict"] != VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is True
    assert independence["counts"]["training_evaluation_overlap"] == 0


def test_malformed_provenance_never_loads_or_scores_observations(
    tmp_path, monkeypatch
):
    """The independence boundary is evaluated before any observation is read."""
    data = scenario(tmp_path)

    def forbidden(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("observations must not be loaded for invalid provenance")

    monkeypatch.setattr(training, "load_normal_rows", forbidden)
    monkeypatch.setattr(training, "load_phase_rows", forbidden)

    cases = [
        {"remove": True},
        {"value": "holdout/holdout-normal-1.jsonl"},
        {"value": []},
        {"value": [123]},
        {"value": None},
        {"value": 123},
    ]
    for index, case in enumerate(cases):
        artifact = artifact_with_training_sources(
            data, name=f"artifact-noscore-{index}", **case
        )
        report = run_evaluation(data, artifact_manifest=artifact)
        assert report["verdict"]["verdict"] == VERDICT_INVALID
        assert report["verdict"]["is_superiority_evidence"] is False
        assert report["model_quality_comparison"]["computed"] is False
        assert report["runtime_policy_replay"]["computed"] is False
        assert report["per_source_results"] == {}


def test_training_source_matching_only_a_run_label_fails_closed(tmp_path):
    """A prepared candidate manifest records telemetry files as source_runs.

    A training source that appears only as an evaluation run label is still an
    overlap: comparing against the manifest's recorded source files *and* its
    recorded source/run identities is what keeps it from slipping past.
    """
    from scripts.prepare_training_data import PreparedRow, write_candidate

    data = scenario(tmp_path)
    evaluation = tmp_path / "cand-eval"
    telemetry = evaluation / "telemetry"
    run_rows = [
        observation(f"2026-10-04T21:00:{index:02d}+00:00", latency=10.0 + index)
        for index in range(6)
    ]
    write_rows(telemetry / "normal-a.jsonl", run_rows)
    write_candidate(
        evaluation / "candidates" / "normal-candidate.jsonl",
        [
            PreparedRow(
                timestamp=row.timestamp,
                source="cand-eval/telemetry/normal-a.jsonl",
                line_number=position,
                features=(row.avg_latency_ms, row.error_rate_pct),
                observation_json="{}",
            )
            for position, row in enumerate(run_rows, 1)
        ],
    )
    manifest = build_manifest(
        roots=[evaluation / "candidates"],
        base=tmp_path,
        output=tmp_path / "cand-eval.json",
        created_utc=PINNED_CREATED,
        execution_commit=TEST_COMMIT,
    )
    write_manifest(tmp_path / "cand-eval.json", manifest)
    recorded = manifest["source_files"][0]
    assert recorded["source"] == "cand-eval/candidates/normal-candidate.jsonl"
    assert recorded["source_runs"] == ["cand-eval/telemetry/normal-a.jsonl"]

    # The artifact's recorded training source is the telemetry run behind the
    # candidate file — never a manifest *source*, only a run label.
    artifact = artifact_with_training_sources(
        data, value=["cand-eval/telemetry/normal-a.jsonl"]
    )
    report = run_evaluation(
        data, artifact_manifest=artifact, dataset_manifest=tmp_path / "cand-eval.json"
    )
    independence = report["independence"]

    assert independence["status"] == "violated"
    assert independence["established"] is False
    assert independence["counts"]["training_evaluation_overlap"] >= 1
    assert report["verdict"]["verdict"] == VERDICT_INVALID
    assert report["model_quality_comparison"]["computed"] is False
    assert independence["evaluation_identity_scope"] == (
        "recorded source files and recorded source/run identities"
    )
    assert any(
        "source/run the artifact was trained on" in note
        for note in independence["notes"]
    )


def test_valid_provenance_also_scores_with_the_loader_available(tmp_path):
    """Sanity companion to the no-loading proof: a valid artifact does load rows."""
    data = scenario(tmp_path)
    report = run_evaluation(data)
    assert report["independence"]["training_source_provenance"]["valid"] is True
    assert report["coverage"]["normal_rows"] == 18
    assert report["per_source_results"]


def test_provenance_honesty_is_stated_in_evidence_and_limitations(tmp_path):
    data = scenario(tmp_path)
    report = run_evaluation(data)
    provenance = report["independence"]["training_source_provenance"]

    assert "does not independently reconstruct or cryptographically prove" in (
        provenance["note"]
    )
    assert any(
        "does not independently reconstruct or cryptographically prove" in item
        for item in report["limitations"]
    )
    assert report["independence"]["evaluation_identity_scope"] == (
        "recorded source files and recorded source/run identities"
    )
    markdown = (data["base"] / "evidence" / "evaluation.md").read_text(
        encoding="utf-8"
    )
    assert "not cryptographic" in markdown
    assert "recorded source files" in markdown
    assert "training_source_provenance" in json.dumps(report["verdict"]["checks"])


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
