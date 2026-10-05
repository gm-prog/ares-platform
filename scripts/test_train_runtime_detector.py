"""Phase 0.21 — tests for the runtime-compatible detector training pipeline."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import math
from pathlib import Path
import subprocess
import sys

import pytest
import torch

from scripts.payment_telemetry import TelemetryObservation
from scripts.train_runtime_detector import (
    DEFAULT_BATCH_SIZE,
    SOURCE_SEPARATION_NOTE,
    THRESHOLD_PARTICIPATION_NOTE,
    DEFAULT_EPOCHS,
    DEFAULT_LEARNING_RATE,
    DEFAULT_SEED,
    PROVENANCE_NOTE,
    DataError,
    RuntimeThresholdReplay,
    TrainConfig,
    TrainingError,
    assert_output_dir_untracked,
    code_provenance,
    compare_methods,
    main,
    read_git_commit,
    run_pipeline,
    train_runtime_autoencoder,
)
from scripts.code_provenance import working_tree_dirty
from services.anomaly_service.artifact import (
    ARTIFACT_FORMAT_VERSION,
    RUNTIME_ARCHITECTURE,
    RUNTIME_THRESHOLD_RULE as CONTRACT_THRESHOLD_RULE,
    RUNTIME_BASELINE_MAX_OBSERVATIONS,
    RUNTIME_THRESHOLD_RULE,
    ArtifactPromotionError,
    load_detector_artifact,
    sha256_file,
)
from services.anomaly_service.model import (
    AnomalyDetector,
    DetectorNotReadyError,
    MetricAutoencoder,
)
from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import FEATURE_ORDER, MetricVectorPayload

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_CONFIG = TrainConfig(epochs=3, batch_size=8, learning_rate=0.02, seed=7)


def observation(
    timestamp: str,
    phase: str = "normal",
    latency: float = 12.0,
    error_rate: float = 0.0,
) -> TelemetryObservation:
    return TelemetryObservation(
        timestamp=timestamp,
        service="payment_service",
        window_seconds=1.0,
        request_count=10,
        error_count=int(round(error_rate / 10)),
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


def build_corpus(tmp_path: Path, *, include_evaluation_phases: bool = True) -> Path:
    """Four normal source/runs plus degraded and recovery windows."""
    directory = tmp_path / "telemetry"
    # Source groups are separated in time so walk-forward order is deterministic.
    groups = [
        ("normal-a", "2026-10-01T10:00", [10.0, 10.4, 9.8, 10.2, 10.1, 9.9]),
        ("normal-b", "2026-10-01T11:00", [12.0, 12.6, 11.8, 12.2, 12.4, 11.9]),
        ("normal-c", "2026-10-01T12:00", [11.0, 11.3, 10.9, 11.4, 11.1, 11.2]),
        ("normal-d", "2026-10-01T13:00", [13.0, 13.5, 12.8, 13.2, 13.1, 12.9]),
    ]
    for name, prefix, latencies in groups:
        rows = [
            observation(f"{prefix}:{index:02d}+00:00", latency=latency)
            for index, latency in enumerate(latencies)
        ]
        write_rows(directory / f"{name}.jsonl", rows)
    if include_evaluation_phases:
        write_rows(
            directory / "degraded-a.jsonl",
            [
                observation(
                    f"2026-10-01T14:00:{index:02d}+00:00",
                    phase="degraded",
                    latency=500.0,
                    error_rate=50.0,
                )
                for index in range(6)
            ],
        )
        write_rows(
            directory / "recovery-a.jsonl",
            [
                observation(
                    f"2026-10-01T15:00:{index:02d}+00:00",
                    phase="recovery",
                    latency=14.0,
                    error_rate=2.0,
                )
                for index in range(6)
            ],
        )
    return directory


def run_test_pipeline(tmp_path: Path, *, config: TrainConfig = TEST_CONFIG):
    corpus = build_corpus(tmp_path)
    inputs = sorted(corpus.glob("*.jsonl"))
    output = tmp_path / "artifact"
    report = run_pipeline(
        input_paths=inputs,
        output_dir=output,
        evidence_json=tmp_path / "evidence.json",
        evidence_markdown=tmp_path / "evidence.md",
        config=config,
        code_commit="test-commit",
    )
    return corpus, inputs, output, report


# --- training correctness ----------------------------------------------------


def test_runtime_architecture_constants_and_model_shapes():
    assert RUNTIME_ARCHITECTURE == (2, 8, 2, 8, 2)
    model = MetricAutoencoder(input_dim=len(FEATURE_ORDER), latent_dim=2)
    shapes = {name: tuple(value.shape) for name, value in model.state_dict().items()}
    assert shapes["encoder.0.weight"] == (8, 2)
    assert shapes["encoder.2.weight"] == (2, 8)
    assert shapes["decoder.0.weight"] == (8, 2)
    assert shapes["decoder.2.weight"] == (2, 8)
    assert model.encoder[0].out_features == 8
    assert model.encoder[2].out_features == 2
    assert model.decoder[0].out_features == 8
    assert model.decoder[2].out_features == 2


def test_configuration_exposes_no_architecture_override():
    assert [item.name for item in dataclasses.fields(TrainConfig)] == [
        "epochs",
        "batch_size",
        "learning_rate",
        "seed",
    ]
    assert TrainConfig().as_dict() == {
        "epochs": DEFAULT_EPOCHS,
        "batch_size": DEFAULT_BATCH_SIZE,
        "learning_rate": DEFAULT_LEARNING_RATE,
        "seed": DEFAULT_SEED,
        "optimizer": "Adam",
        "loss": "mean squared error (MSELoss)",
        "device": "CPU",
        "torch_threads": 1,
    }


def test_training_uses_exactly_two_features_and_produces_finite_weights():
    vectors = [[0.0, 0.0], [1.0, 0.5], [-1.0, 0.2], [0.5, -0.5], [0.2, 0.1]]
    model, loss = train_runtime_autoencoder(vectors, TEST_CONFIG)
    assert math.isfinite(loss)
    for value in model.state_dict().values():
        assert bool(torch.isfinite(value).all())
    for name in model.state_dict():
        assert "encoder" in name or "decoder" in name
    with pytest.raises(DataError):
        train_runtime_autoencoder([[0.0, 0.0], [math.inf, 0.0]], TEST_CONFIG)
    with pytest.raises(DataError):
        train_runtime_autoencoder([[0.0, 0.0]], TEST_CONFIG)


def test_seed_is_deterministic_and_configurable():
    vectors = [[0.0, 0.1], [1.0, 0.4], [-1.2, 0.2], [0.3, -0.2], [0.6, 0.9]]
    first, _ = train_runtime_autoencoder(vectors, TEST_CONFIG)
    second, _ = train_runtime_autoencoder(vectors, TEST_CONFIG)
    other, _ = train_runtime_autoencoder(
        vectors, dataclasses.replace(TEST_CONFIG, seed=99)
    )
    for name, value in first.state_dict().items():
        assert torch.equal(value, second.state_dict()[name])
    assert any(
        not torch.equal(value, other.state_dict()[name])
        for name, value in first.state_dict().items()
    )


@pytest.mark.parametrize(
    "config",
    [
        {"epochs": 0},
        {"epochs": 1.5},
        {"batch_size": 0},
        {"learning_rate": 0.0},
        {"learning_rate": float("nan")},
        {"seed": "42"},
    ],
)
def test_invalid_training_configuration_fails_clearly(config):
    with pytest.raises(TrainingError):
        dataclasses.replace(TEST_CONFIG, **config)


# --- data separation ---------------------------------------------------------


def test_only_explicit_normal_rows_are_eligible(tmp_path):
    corpus = build_corpus(tmp_path)
    dataset = corpus / "mixed.jsonl"
    rows = [
        observation("2026-10-02T10:00:00+00:00", latency=10.0),
        observation("2026-10-02T10:00:01+00:00", phase="degraded", latency=500.0),
        observation("2026-10-02T10:00:02+00:00", phase="recovery", latency=14.0),
        observation("2026-10-02T10:00:03+00:00", latency=10.5),
    ]
    legacy = rows[0].model_dump(mode="json")
    legacy.pop("experiment_phase")
    dataset.write_text(
        "".join(
            row.model_dump_json() + "\n" for row in rows
        ) + json.dumps(legacy) + "\n",
        encoding="utf-8",
    )
    from scripts.train_runtime_detector import load_normal_rows

    loaded = load_normal_rows([dataset])
    assert [row.raw[0] for row in loaded] == [10.0, 10.5]


def test_degraded_and_recovery_rows_never_influence_training(tmp_path):
    """Identical normal rows must give identical weights with/without bad phases."""
    with_eval = build_corpus(tmp_path / "with", include_evaluation_phases=True)
    without_eval = build_corpus(tmp_path / "without", include_evaluation_phases=False)
    config = TEST_CONFIG
    report_a = run_pipeline(
        input_paths=sorted(with_eval.glob("*.jsonl")),
        output_dir=tmp_path / "artifact-a",
        evidence_json=tmp_path / "a.json",
        evidence_markdown=tmp_path / "a.md",
        config=config,
    )
    report_b = run_pipeline(
        input_paths=sorted(without_eval.glob("*.jsonl")),
        output_dir=tmp_path / "artifact-b",
        evidence_json=tmp_path / "b.json",
        evidence_markdown=tmp_path / "b.md",
        config=config,
    )
    weights_a = Path(report_a["artifact"]["weights_path"]).read_bytes()
    weights_b = Path(report_b["artifact"]["weights_path"]).read_bytes()
    assert weights_a == weights_b
    assert report_a["normalization"] == report_b["normalization"]
    assert report_a["corpus_inventory"]["degraded_rows"] == 6
    assert report_b["corpus_inventory"]["degraded_rows"] == 0


def test_normalization_is_fitted_from_training_normals_only(tmp_path):
    corpus, _, _, report = run_test_pipeline(tmp_path)
    from scripts.train_runtime_detector import load_normal_rows

    normals = load_normal_rows(sorted(corpus.glob("normal-*.jsonl")))
    expected = DetectorNormalization.fit_normal_vectors([row.raw for row in normals])
    assert report["normalization"] == expected.to_dict()
    # The same normalization round-trips through the manifest contract.
    round_tripped = DetectorNormalization.from_dict(report["normalization"])
    assert round_tripped.latency_mean_ms == pytest.approx(expected.latency_mean_ms)
    assert round_tripped.latency_population_sd_ms == pytest.approx(
        expected.latency_population_sd_ms
    )


def test_source_runs_are_never_split_between_training_and_validation(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    assert len(report["folds"]) == 3  # four normal groups -> three later folds
    for fold in report["folds"]:
        training = set(fold["training"]["sources"])
        validation = fold["validation"]["source"]
        assert validation not in training
        assert len(training) == fold["fold"]


# --- artifact generation -----------------------------------------------------


def test_manifest_matches_runtime_contract_and_is_always_draft(tmp_path):
    _, _, output, report = run_test_pipeline(tmp_path)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format_version"] == ARTIFACT_FORMAT_VERSION
    assert manifest["model_type"] == "metric_autoencoder"
    assert manifest["architecture"] == list(RUNTIME_ARCHITECTURE)
    assert manifest["feature_order"] == list(FEATURE_ORDER)
    assert manifest["threshold_rule"] == dict(RUNTIME_THRESHOLD_RULE)
    assert manifest["threshold_rule"] == {
        "kind": "dynamic_baseline",
        "statistic": "mean_plus_multiplier_times_population_stdev",
        "warmup_samples": 50,
        "fallback_threshold": 0.5,
        "multiplier": 3.0,
        "baseline_update": "sub_threshold_only",
        "max_observations": RUNTIME_BASELINE_MAX_OBSERVATIONS,
    }
    assert manifest["normalization"] == report["normalization"]
    assert manifest["promotion_status"] == "draft"
    assert manifest["weights_file"] == "weights.pt"
    assert manifest["weights_sha256"] == sha256_file(output / "weights.pt")
    assert manifest["artifact_id"] == report["artifact"]["artifact_id"]
    provenance = manifest["training_provenance"]
    assert provenance["phase"] == "0.21"
    assert provenance["code_commit"] == "test-commit"
    assert provenance["training_config"]["seed"] == TEST_CONFIG.seed
    assert provenance["corpus_sha256"] == report["corpus_inventory"]["corpus_sha256"]
    # Commit semantics must be honest: the execution commit is recorded, a
    # future "source commit" is never inferred, and the note says so.
    assert provenance["training_execution_commit"] == "test-commit"
    assert provenance["artifact_source_commit"] is None
    assert provenance["provenance_note"] == PROVENANCE_NOTE
    assert provenance["working_tree_dirty"] in (True, False, None)
    assert manifest["threshold_rule"] == CONTRACT_THRESHOLD_RULE


def test_artifact_loads_only_with_allow_unapproved(tmp_path):
    _, _, output, _ = run_test_pipeline(tmp_path)
    manifest_path = output / "manifest.json"
    inspection = load_detector_artifact(manifest_path=manifest_path, require_approved=False)
    assert inspection.manifest.promotion_status == "draft"
    assert list(inspection.manifest.architecture) == list(RUNTIME_ARCHITECTURE)
    with pytest.raises(ArtifactPromotionError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "unapproved_artifact"


def test_validate_cli_accepts_draft_only_with_allow_unapproved_flag(tmp_path):
    _, _, output, _ = run_test_pipeline(tmp_path)
    base = [
        sys.executable,
        str(PROJECT_ROOT / "scripts" / "validate_detector_artifact.py"),
        "--manifest",
        str(output / "manifest.json"),
    ]
    allowed = subprocess.run(base + ["--allow-unapproved"], capture_output=True, text=True)
    assert allowed.returncode == 0, allowed.stderr
    rejected = subprocess.run(base, capture_output=True, text=True)
    assert rejected.returncode == 1
    assert "unapproved_artifact" in rejected.stdout + rejected.stderr


def test_experimental_architecture_cannot_validate(tmp_path):
    _, _, output, _ = run_test_pipeline(tmp_path)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    manifest["architecture"] = [2, 4, 1, 4, 2]
    experimental = tmp_path / "experimental"
    experimental.mkdir()
    (experimental / "weights.pt").write_bytes((output / "weights.pt").read_bytes())
    (experimental / "manifest.json").write_text(
        json.dumps(manifest), encoding="utf-8"
    )
    result = subprocess.run(
        [
            sys.executable,
            str(PROJECT_ROOT / "scripts" / "validate_detector_artifact.py"),
            "--manifest",
            str(experimental / "manifest.json"),
            "--weights",
            str(experimental / "weights.pt"),
            "--allow-unapproved",
        ],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert "incompatible_artifact" in result.stdout + result.stderr


def test_evidence_document_records_required_provenance(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    text = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "[2, 8, 2, 8, 2]" in text
    assert report["artifact"]["weights_sha256"] in text
    assert "draft" in text
    for section in (
        "Conclusion (read first)",
        "Configuration",
        "Corpus inventory",
        "Comparable evaluation",
        "Runtime-policy measurements",
        "Workload context",
        "Limitations",
    ):
        assert section in text
    assert set(report["answers"]) == {
        "A_normal_data_used",
        "B_source_distribution",
        "C_held_out_reconstruction",
        "D_phase_behavior",
        "E_advantage_vs_baseline",
        "F_repetition_across_runs",
        "G_workload_confounding",
        "H_evidence_availability",
    }
    for fold in report["folds"]:
        for method in ("autoencoder", "mean_vector_baseline"):
            streams = fold["runtime_policy"]["streams"][method]
            assert streams["degraded"]["n"] == 6
            assert streams["recovery"]["n"] == 6
            assert streams["validation_normal"]["by_source"]
            assert "true_positives" in streams["degraded"]


# --- Phase 0.21.2 wording truthfulness ---------------------------------------


def test_no_false_claim_of_committed_raw_evidence(tmp_path):
    """Raw evidence is Git-ignored: rendered evidence must not claim otherwise."""
    _, _, _, report = run_test_pipeline(tmp_path)
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "committed alongside" not in markdown
    availability = report["evidence_availability"]
    assert availability["raw_evidence_tracked_in_git"] is False
    assert availability["generated_this_run"] is True
    assert "not tracked by Git" in availability["note"]
    assert "not equivalent to" in availability["note"]
    assert "Evidence availability" in markdown
    assert "Raw evidence tracked by Git: false" in markdown
    # Repository truth: no raw 0.21 evidence is tracked.
    tracked = subprocess.run(
        ["git", "ls-files", "data/telemetry"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    ).stdout.strip()
    assert tracked == ""


def test_documentation_does_not_claim_git_holds_raw_evidence():
    doc = (PROJECT_ROOT / "docs" / "phase-0.21-runtime-detector-training.md").read_text(
        encoding="utf-8"
    )
    assert "committed alongside" not in doc
    assert "not present in the Git tree" in doc
    assert "neither regenerated nor reconstructed" in doc
    assert "historical" in doc
    # A summary must never be presented as raw evidence.
    assert "not a substitute for raw" in doc

def test_source_separation_wording_distinguishes_held_out_from_reused(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    separation = report["source_separation"]
    assert separation["held_out"] == "normal windows only, by whole source/run (walk-forward)"
    assert "degraded and recovery" in separation["reused_evaluation_rows"]
    assert separation["analysis_unit"] == "source/run"
    assert separation["note"] == SOURCE_SEPARATION_NOTE
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "reused across folds" in markdown
    assert "not independent" in markdown or "nested" in markdown
    doc = (PROJECT_ROOT / "docs" / "phase-0.21-runtime-detector-training.md").read_text(
        encoding="utf-8"
    )
    assert "applies to normal data" in doc
    assert "reused in every" in doc
    # The over-broad phrasing must be gone.
    assert "held-out, source-separated normal, degraded, and recovery" not in doc


def test_threshold_wording_is_precise_about_runtime_replay(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    participation = report["threshold_participation"]
    assert set(participation["excluded_from"]) == {
        "normalization fitting",
        "model-weight training",
        "threshold selection",
    }
    assert "state machine" in participation["runtime_policy_replay"]
    assert participation["note"] == THRESHOLD_PARTICIPATION_NOTE
    assert "do not participate in normalization fitting" in participation["note"]
    assert "passed through the frozen state machine" in participation["note"]
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "do not participate in normalization fitting" in markdown
    for source in (
        PROJECT_ROOT / "docs" / "phase-0.21-runtime-detector-training.md",
        PROJECT_ROOT / "scripts" / "train_runtime_detector.py",
    ):
        text = source.read_text(encoding="utf-8")
        # Too-broad claim: degraded/recovery never affect any runtime threshold.
        assert "never influence any threshold" not in text
        assert "never fit normalization, weights, or any threshold" not in text
        assert "never influence fitting, threshold selection" not in text


def test_evidence_answer_reports_availability(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    answer = report["answers"]["H_evidence_availability"]
    assert "not tracked by Git" in answer
    assert "not regenerated" in answer
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "H_evidence_availability" in markdown


# --- runtime policy equivalence ---------------------------------------------


def test_replay_policy_matches_runtime_detector_exactly():
    model = MetricAutoencoder(input_dim=len(FEATURE_ORDER), latent_dim=2)
    normalization = DetectorNormalization(latency_mean_ms=12.0, latency_population_sd_ms=1.5)
    rows = [
        MetricVectorPayload(avg_latency_ms=12.0 + index * 0.4, error_rate_pct=index % 3)
        for index in range(120)
    ]
    detector = AnomalyDetector()
    detector.model = model
    detector.normalization = normalization
    detector.is_ready = True
    detector.reset_baseline()

    replay = RuntimeThresholdReplay()
    for row in rows:
        expected = detector.detect(row)
        vectors = normalization.transform_vector(row.to_vector())
        threshold, is_anomaly = replay.observe(
            float(
                torch.mean(
                    (torch.tensor([vectors]) - model(torch.tensor([vectors]))) ** 2
                ).item()
            )
        )
        # The detector rounds reported values to six decimals.
        assert threshold == pytest.approx(expected.threshold, abs=2e-6)
        assert is_anomaly == expected.is_anomaly
    assert list(replay.losses) == pytest.approx(list(detector.baseline_losses))
    assert replay.threshold() == pytest.approx(
        detector.calculate_dynamic_threshold(), abs=2e-6
    )


# --- Phase 0.21.1 corrective tests -------------------------------------------


def _synthetic_fold(
    fold: int,
    *,
    offline_ae_normal_fp: int,
    offline_base_normal_fp: int,
    offline_ae_degraded: int = 48,
    offline_base_degraded: int = 48,
    runtime_ae_normal_fp: int,
    runtime_base_normal_fp: int,
    runtime_ae_degraded: int = 48,
    runtime_base_degraded: int = 48,
    runtime_ae_threshold_max: float = 0.5,
    runtime_base_threshold_max: float = 0.5,
) -> dict:
    """Minimal fold record shaped exactly like the pipeline's fold output."""
    return {
        "fold": fold,
        "offline_training_error_rule": {
            "autoencoder": {
                "validation_normal": {"flagged": offline_ae_normal_fp},
                "degraded": {"flagged": offline_ae_degraded},
            },
            "mean_vector_baseline": {
                "validation_normal": {"flagged": offline_base_normal_fp},
                "degraded": {"flagged": offline_base_degraded},
            },
        },
        "runtime_policy": {
            "streams": {
                "autoencoder": {
                    "validation_normal": {
                        "flagged": runtime_ae_normal_fp,
                        "threshold_max": runtime_ae_threshold_max,
                    },
                    "degraded": {"flagged": runtime_ae_degraded},
                },
                "mean_vector_baseline": {
                    "validation_normal": {
                        "flagged": runtime_base_normal_fp,
                        "threshold_max": runtime_base_threshold_max,
                    },
                    "degraded": {"flagged": runtime_base_degraded},
                },
            }
        },
    }


def _score_scale_folds(count: int = 14) -> list[dict]:
    """The observed Phase 0.21 shape: autoencoder better only under the policy view."""
    return [
        _synthetic_fold(
            index + 1,
            offline_ae_normal_fp=1,
            offline_base_normal_fp=0,
            runtime_ae_normal_fp=0,
            runtime_base_normal_fp=8,
        )
        for index in range(count)
    ]


def test_runtime_policy_cannot_yield_a_model_quality_advantage_verdict():
    folds = _score_scale_folds()
    comparison = compare_methods(folds)
    policy = comparison["runtime_policy"]
    assert policy["verdict"] == "not_comparable_due_to_score_scale"
    assert policy["comparison_validity"] == "invalid_for_model_quality_comparison"
    assert policy["is_superiority_evidence"] is False
    assert "fallback" in policy["reason"]
    assert comparison["model_quality_conclusion"]["verdict"] == "no_demonstrated_advantage"
    assert comparison["model_quality_conclusion"]["basis"] == "offline_training_error_rule"
    # Raw measurements survive even though they never become a verdict.
    assert policy["observed_fold_counts"]["autoencoder_more_degraded_flags_folds"] == 0
    assert policy["fallback_pinned_folds"]["mean_vector_baseline"] == len(folds)
    assert policy["fallback_pinned_folds"]["autoencoder"] == len(folds)
    # The banned formal verdict never appears anywhere in the comparison payload.
    assert "repeated_tradeoff_advantage" not in json.dumps(comparison)


def test_offline_rule_still_reports_no_demonstrated_advantage_conservatively():
    comparison = compare_methods(_score_scale_folds())
    offline = comparison["offline_training_error_rule"]
    assert offline["comparison_validity"] == "valid_for_model_comparison"
    assert offline["verdict"] in (
        "no_demonstrated_advantage",
        "inconclusive",
        "repeated_tradeoff_improvement",
    )
    # More normal false positives in every fold means no advantage, not a win.
    assert offline["verdict"] != "repeated_tradeoff_improvement"
    assert offline["autoencoder_normal_regression_folds"] == 14


def test_runtime_policy_measurements_are_preserved(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    aggregate = report["aggregate"]
    for method in ("autoencoder", "mean_vector_baseline"):
        for stream in ("validation_normal", "degraded", "recovery"):
            entry = aggregate["runtime_policy"][method][stream]
            assert entry["rows"] > 0
            assert "flagged" in entry
    assert "runtime_policy_fallback_pinned_folds" in aggregate
    for fold in report["folds"]:
        for method in ("autoencoder", "mean_vector_baseline"):
            stream = fold["runtime_policy"]["streams"][method]["validation_normal"]
            assert "threshold_min" in stream and "threshold_max" in stream
            assert stream["scores"]["n"] == stream["n"]


def test_evidence_wording_is_not_misleading(tmp_path):
    _, _, _, report = run_test_pipeline(tmp_path)
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    payload = json.loads((tmp_path / "evidence.json").read_text(encoding="utf-8"))
    combined = markdown + json.dumps(payload)

    # Required corrective language.
    assert "not_comparable_due_to_score_scale" in combined
    assert "invalid_for_model_quality_comparison" in combined
    assert "not comparable due to score scale" in markdown
    assert "policy/score-scale interaction" in markdown
    assert "not evidence of better anomaly detection" in markdown
    assert "no demonstrated advantage" in markdown.lower()

    # The misleading formal verdict must be gone entirely, and the policy view
    # must never be headlined as a win.
    assert "repeated_tradeoff_advantage" not in combined
    assert "autoencoder wins" not in markdown.lower()
    assert payload["aggregate"]["comparison"]["runtime_policy"][
        "is_superiority_evidence"
    ] is False
    assert payload["aggregate"]["comparison"]["model_quality_conclusion"][
        "verdict"
    ] == "no_demonstrated_advantage"


def test_evaluation_repetition_is_qualified(tmp_path):
    _, inputs, _, report = run_test_pipeline(tmp_path)
    repetition = report["evaluation_repetition"]
    assert repetition["folds"] == len(report["folds"])
    assert repetition["degraded_rows_per_fold"] == 6
    assert repetition["degraded_row_evaluations"] == 6 * repetition["folds"]
    assert "not" in repetition["note"] and "independent experiments" in repetition["note"]
    markdown = (tmp_path / "evidence.md").read_text(encoding="utf-8")
    assert "repeated, nested observations" in markdown
    assert "source/run is the" in markdown.lower()
    assert any("degraded" in row.name for row in inputs)


def test_provenance_distinguishes_execution_commit_from_source_commit():
    baseline = code_provenance("deadbeef")
    assert baseline["training_execution_commit"] == "deadbeef"
    assert baseline["artifact_source_commit"] is None
    assert baseline["note"] == PROVENANCE_NOTE
    # The execution commit is echoed, never replaced by a guessed or future SHA.
    assert code_provenance(None)["training_execution_commit"] is None
    assert code_provenance(None)["artifact_source_commit"] is None
    assert working_tree_dirty() in (True, False, None)


def test_artifact_provenance_does_not_fabricate_a_source_commit(tmp_path):
    _, _, output, report = run_test_pipeline(tmp_path)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    provenance = manifest["training_provenance"]
    assert provenance["training_execution_commit"] == "test-commit"
    assert provenance["artifact_source_commit"] is None
    assert provenance["code_commit"] == provenance["training_execution_commit"]
    assert report["code_provenance"]["artifact_source_commit"] is None
    assert report["code_provenance"]["training_execution_commit"] == "test-commit"


def test_manifest_threshold_rule_is_the_authoritative_phase_0_20_rule(tmp_path):
    _, _, output, _ = run_test_pipeline(tmp_path)
    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["threshold_rule"] == CONTRACT_THRESHOLD_RULE
    assert manifest["threshold_rule"]["max_observations"] == 1000
    # The pipeline defines no second threshold constant of its own.
    source = (PROJECT_ROOT / "scripts" / "train_runtime_detector.py").read_text(
        encoding="utf-8"
    )
    assert "RUNTIME_BASELINE_MAX_OBSERVATIONS =" not in source
    assert "RUNTIME_THRESHOLD_RULE =" not in source
    assert "from services.anomaly_service.artifact import" in source


def test_no_duplicate_phase_0_20_implementation_is_introduced():
    """The 0.21 branch must reuse the authoritative Phase 0.20 contract files."""
    artifact_module = (
        PROJECT_ROOT / "services" / "anomaly_service" / "artifact.py"
    ).read_text(encoding="utf-8")
    # Single definition of the constants; no shadow copies in the 0.21 pipeline.
    assert artifact_module.count("RUNTIME_BASELINE_MAX_OBSERVATIONS = 1000") == 1
    assert artifact_module.count('RUNTIME_THRESHOLD_RULE: dict[str, Any] = {') == 1
    pipeline = (PROJECT_ROOT / "scripts" / "train_runtime_detector.py").read_text(
        encoding="utf-8"
    )
    assert "load_detector_artifact" in pipeline  # reuses the Phase 0.20 loader
    assert "class DetectorArtifactManifest" not in pipeline
    assert "class DetectorNormalization" not in pipeline
    assert "def sha256_file" not in pipeline
    assert "from services.anomaly_service.artifact import" in pipeline


def test_runtime_policy_values_are_the_frozen_constants():
    assert AnomalyDetector.WARMUP_SAMPLES == 50
    assert AnomalyDetector.FALLBACK_THRESHOLD == 0.5
    assert RUNTIME_THRESHOLD_RULE["multiplier"] == 3.0
    assert RUNTIME_BASELINE_MAX_OBSERVATIONS == 1000
    assert AnomalyDetector().baseline_losses.maxlen == 1000


# --- safety ------------------------------------------------------------------


def test_weights_cannot_be_written_into_tracked_source_tree():
    assert_output_dir_untracked(PROJECT_ROOT / "data" / "telemetry" / "training" / "x")
    with pytest.raises(TrainingError):
        assert_output_dir_untracked(PROJECT_ROOT / "scripts" / "artifacts")
    with pytest.raises(TrainingError):
        assert_output_dir_untracked(PROJECT_ROOT / "services" / "anomaly_service")


def test_training_never_registers_weights_with_runtime_detector(tmp_path):
    before = sorted(path.relative_to(PROJECT_ROOT).as_posix() for path in PROJECT_ROOT.rglob("*.pt"))
    _, _, output, _ = run_test_pipeline(tmp_path)
    after = sorted(path.relative_to(PROJECT_ROOT).as_posix() for path in PROJECT_ROOT.rglob("*.pt"))
    assert before == after
    assert not str(output).startswith(str(PROJECT_ROOT))
    fresh = AnomalyDetector()
    assert fresh.is_ready is False
    assert fresh.artifact_manifest is None
    assert fresh.status() == {"ready": False, "artifact": None}
    with pytest.raises(DetectorNotReadyError):
        fresh.detect(MetricVectorPayload(avg_latency_ms=10.0, error_rate_pct=0.0))


def test_module_has_no_environment_or_default_path_autoloading():
    source = (PROJECT_ROOT / "scripts" / "train_runtime_detector.py").read_text(
        encoding="utf-8"
    )
    assert "os.environ" not in source
    assert "getenv" not in source
    assert "load_artifact(" not in source.replace("load_detector_artifact", "")
    model_source = (PROJECT_ROOT / "services" / "anomaly_service" / "model.py").read_text(
        encoding="utf-8"
    )
    assert "os.environ" not in model_source  # no env-var auto-loading path exists


def test_weights_sha_is_independent_of_manifest_and_matches_bytes(tmp_path):
    _, _, output, report = run_test_pipeline(tmp_path)
    digest = hashlib.sha256((output / "weights.pt").read_bytes()).hexdigest()
    assert digest == report["artifact"]["weights_sha256"]
    assert digest == json.loads((output / "manifest.json").read_text())["weights_sha256"]


# --- CLI exit codes ----------------------------------------------------------


def test_cli_missing_input_exits_with_data_error(tmp_path):
    code = main(
        [
            "--input",
            str(tmp_path / "absent.jsonl"),
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ]
    )
    assert code == 2


def test_cli_insufficient_source_groups_exits_with_data_error(tmp_path):
    single = build_corpus(tmp_path)
    inputs = [single / "normal-a.jsonl", single / "normal-b.jsonl"]
    code = main(
        [
            "--input",
            *[str(item) for item in inputs],
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
        ]
    )
    assert code == 2


def test_cli_degenerate_latency_fails_without_writing_weights(tmp_path):
    paths = [
        write_rows(
            tmp_path / f"flat-{name}.jsonl",
            [
                observation(f"2026-10-01T{hour:02d}:00:{index:02d}+00:00", latency=11.0)
                for index in range(6)
            ],
        )
        for name, hour in (("a", 10), ("b", 11), ("c", 12))
    ]
    code = main(
        [
            "--input",
            *[str(path) for path in paths],
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(tmp_path / "evidence"),
            "--epochs",
            "2",
        ]
    )
    assert code == 1
    assert not (tmp_path / "artifact" / "weights.pt").exists()


def test_cli_success_path_writes_evidence_and_returns_zero(tmp_path):
    corpus = build_corpus(tmp_path)
    output = tmp_path / "artifact"
    evidence = tmp_path / "evidence"
    code = main(
        [
            "--input",
            *[str(item) for item in sorted(corpus.glob("*.jsonl"))],
            "--output-dir",
            str(output),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "8",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
        ]
    )
    assert code == 0
    assert (evidence / "runtime-detector-evaluation.json").exists()
    assert (evidence / "runtime-detector-evaluation.md").exists()
    payload = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    assert payload["configuration"]["training"]["seed"] == 7
    assert payload["code_commit"] == read_git_commit()


# =============================================================================
# Phase 0.22 dataset-manifest <-> training integration (regression coverage).
#
# These tests exercise the bridge directly through run_pipeline()/main():
#     manifest -> verification -> training -> evidence identity
# and prove the fail-closed side effects (no artifact, no evidence) rather than
# only asserting that an exception was raised.
# =============================================================================

MANIFEST_CREATED_UTC = "2026-10-03T00:00:00+00:00"
#: The manifest contract requires a hexadecimal execution commit or null; the
#: training evidence field itself records free-form identifiers.
MANIFEST_COMMIT = "0123456789abcdef0123456789abcdef01234567"


def build_dataset_manifest(tmp_path: Path, corpus: Path) -> tuple[Path, dict]:
    """Build a real Phase 0.22 manifest for ``corpus`` using the official builder."""
    from scripts.dataset_evidence import build_manifest, write_manifest

    manifest_path = tmp_path / "dataset-manifest.json"
    manifest = build_manifest(
        roots=[corpus],
        base=tmp_path,
        output=manifest_path,
        created_utc=MANIFEST_CREATED_UTC,
        execution_commit=MANIFEST_COMMIT,
    )
    write_manifest(manifest_path, manifest)
    return manifest_path, manifest


def training_run_paths(tmp_path: Path) -> dict:
    return {
        "output_dir": tmp_path / "artifact",
        "evidence_json": tmp_path / "evidence" / "runtime-detector-evaluation.json",
        "evidence_markdown": tmp_path / "evidence" / "runtime-detector-evaluation.md",
    }


def assert_no_training_outputs(paths: dict) -> None:
    """No artifact, no weights, no manifest, and no evidence may be written."""
    output_dir = paths["output_dir"]
    assert not output_dir.exists() or list(output_dir.iterdir()) == []
    assert not (output_dir / "weights.pt").exists()
    assert not (output_dir / "manifest.json").exists()
    assert not paths["evidence_json"].exists()
    assert not paths["evidence_markdown"].exists()


def test_training_with_a_valid_manifest_records_verified_dataset_identity(tmp_path):
    """Success path: the verified manifest gates training and identity is recorded."""
    corpus = build_corpus(tmp_path)
    inputs = sorted(corpus.glob("*.jsonl"))
    manifest_path, manifest = build_dataset_manifest(tmp_path, corpus)
    paths = training_run_paths(tmp_path)

    report = run_pipeline(
        input_paths=inputs,
        output_dir=paths["output_dir"],
        evidence_json=paths["evidence_json"],
        evidence_markdown=paths["evidence_markdown"],
        config=TEST_CONFIG,
        code_commit="test-commit",
        dataset_manifest=manifest_path,
        dataset_base_dir=tmp_path,
    )

    dataset = report["dataset"]
    assert dataset["dataset_manifest_version"] == 1
    assert dataset["dataset_manifest_sha256"] == hashlib.sha256(
        manifest_path.read_bytes()
    ).hexdigest()
    assert dataset["dataset_id"] == manifest["dataset_id"]
    assert dataset["corpus_sha256"] == manifest["corpus_sha256"]
    assert dataset["corpus_sha256_kind"] == "portable_dataset_manifest_v1"
    assert dataset["verification"]["verified"] is True
    assert dataset["verification"]["mismatches"] == []
    assert dataset["input_file_count"] == len(manifest["source_files"]) == 6

    # The recorded inventory is the manifest's, not an echoed caller label.
    recorded_sources = [entry["source"] for entry in dataset["input_files"]]
    assert recorded_sources == [entry["source"] for entry in manifest["source_files"]]
    for entry, manifest_entry in zip(dataset["input_files"], manifest["source_files"]):
        assert entry["sha256"] == manifest_entry["sha256"]
        assert entry["row_count"] == manifest_entry["row_count"]

    # Training produced a draft artifact and the evidence files exist.
    assert report["artifact"]["promotion_status"] == "draft"
    assert (paths["output_dir"] / "weights.pt").exists()
    assert paths["evidence_json"].exists()
    assert paths["evidence_markdown"].exists()
    written = json.loads(paths["evidence_json"].read_text(encoding="utf-8"))
    assert written["dataset"]["dataset_manifest_sha256"] == dataset[
        "dataset_manifest_sha256"
    ]


def test_training_with_a_changed_dataset_fails_closed_without_outputs(tmp_path):
    """Mismatch path: a changed recorded file refuses training with no side effects."""
    corpus = build_corpus(tmp_path)
    manifest_path, _ = build_dataset_manifest(tmp_path, corpus)
    target = corpus / "normal-b.jsonl"
    original = target.read_bytes()
    mutated = original.replace(b'"avg_latency_ms":12.2', b'"avg_latency_ms":12.9', 1)
    assert mutated != original and len(mutated) == len(original)
    target.write_bytes(mutated)
    paths = training_run_paths(tmp_path)

    with pytest.raises(DataError) as error:
        run_pipeline(
            input_paths=sorted(corpus.glob("*.jsonl")),
            output_dir=paths["output_dir"],
            evidence_json=paths["evidence_json"],
            evidence_markdown=paths["evidence_markdown"],
            config=TEST_CONFIG,
            code_commit="test-commit",
            dataset_manifest=manifest_path,
            dataset_base_dir=tmp_path,
        )
    assert "verification failed" in str(error.value)
    assert_no_training_outputs(paths)


def test_training_with_an_unrecorded_extra_file_fails_closed(tmp_path):
    """Mismatch path: an unrecorded JSONL under a recorded root refuses training."""
    corpus = build_corpus(tmp_path)
    manifest_path, _ = build_dataset_manifest(tmp_path, corpus)
    write_rows(
        corpus / "normal-extra.jsonl",
        [observation("2026-10-01T16:00:00+00:00", latency=15.0)],
    )
    paths = training_run_paths(tmp_path)

    with pytest.raises(DataError) as error:
        run_pipeline(
            input_paths=sorted(corpus.glob("*.jsonl")),
            output_dir=paths["output_dir"],
            evidence_json=paths["evidence_json"],
            evidence_markdown=paths["evidence_markdown"],
            config=TEST_CONFIG,
            code_commit="test-commit",
            dataset_manifest=manifest_path,
            dataset_base_dir=tmp_path,
        )
    assert "verification failed" in str(error.value)
    assert_no_training_outputs(paths)


def test_training_with_inputs_outside_the_manifest_fails_closed(tmp_path):
    """Mismatch path: supplying a different dataset refuses training."""
    corpus = build_corpus(tmp_path / "manifested")
    manifest_path, _ = build_dataset_manifest(tmp_path / "manifested", corpus)
    other = build_corpus(tmp_path / "other")
    paths = training_run_paths(tmp_path)

    with pytest.raises(DataError) as error:
        run_pipeline(
            input_paths=sorted(other.glob("*.jsonl")),
            output_dir=paths["output_dir"],
            evidence_json=paths["evidence_json"],
            evidence_markdown=paths["evidence_markdown"],
            config=TEST_CONFIG,
            code_commit="test-commit",
            dataset_manifest=manifest_path,
            dataset_base_dir=tmp_path / "manifested",
        )
    assert "verification failed" in str(error.value)
    assert_no_training_outputs(paths)


@pytest.mark.parametrize(
    "mutate",
    [
        pytest.param(lambda m: m.pop("hash_algorithm"), id="missing-hash-algorithm"),
        pytest.param(lambda m: m.pop("created_utc"), id="missing-created-utc"),
        pytest.param(
            lambda m: m.__setitem__("dataset_id", "ares-dataset-" + "0" * 16),
            id="corrupt-dataset-id",
        ),
        pytest.param(
            lambda m: m.__setitem__("corpus_sha256", "0" * 64),
            id="corrupt-corpus-hash",
        ),
        pytest.param(
            lambda m: m.__setitem__("hash_algorithm", "md5"), id="invalid-hash-algorithm"
        ),
        pytest.param(
            lambda m: m["source_files"][0].__setitem__("source", "../escape.jsonl"),
            id="escaping-source-path",
        ),
    ],
)
def test_training_with_an_invalid_manifest_fails_before_training(tmp_path, mutate):
    """Invalid manifests are refused during load, before any training happens."""
    corpus = build_corpus(tmp_path)
    manifest_path, _ = build_dataset_manifest(tmp_path, corpus)
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    mutate(payload)
    manifest_path.write_text(
        json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    paths = training_run_paths(tmp_path)

    with pytest.raises(DataError) as error:
        run_pipeline(
            input_paths=sorted(corpus.glob("*.jsonl")),
            output_dir=paths["output_dir"],
            evidence_json=paths["evidence_json"],
            evidence_markdown=paths["evidence_markdown"],
            config=TEST_CONFIG,
            code_commit="test-commit",
            dataset_manifest=manifest_path,
            dataset_base_dir=tmp_path,
        )
    assert "dataset manifest could not be used" in str(error.value)
    assert_no_training_outputs(paths)


def test_manifest_verification_failure_writes_no_evidence_via_cli(tmp_path, capsys):
    """CLI proof: a mismatch exits with the data-error code and writes nothing."""
    corpus = build_corpus(tmp_path)
    manifest_path, _ = build_dataset_manifest(tmp_path, corpus)
    target = corpus / "normal-c.jsonl"
    target.write_bytes(target.read_bytes().replace(b"11.3", b"11.9"))
    output = tmp_path / "artifact"
    evidence = tmp_path / "evidence"

    code = main(
        [
            "--input",
            *[str(item) for item in sorted(corpus.glob("*.jsonl"))],
            "--output-dir",
            str(output),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "8",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
            "--dataset-manifest",
            str(manifest_path),
            "--dataset-base-dir",
            str(tmp_path),
        ]
    )
    captured = capsys.readouterr()
    assert code == 2
    assert "verification failed" in captured.err
    assert_no_training_outputs(
        {
            "output_dir": output,
            "evidence_json": evidence / "runtime-detector-evaluation.json",
            "evidence_markdown": evidence / "runtime-detector-evaluation.md",
        }
    )


def test_training_without_a_manifest_keeps_the_legacy_path(tmp_path):
    """The manifest integration is optional: the Phase 0.21 path is unchanged."""
    corpus = build_corpus(tmp_path)
    paths = training_run_paths(tmp_path)

    report = run_pipeline(
        input_paths=sorted(corpus.glob("*.jsonl")),
        output_dir=paths["output_dir"],
        evidence_json=paths["evidence_json"],
        evidence_markdown=paths["evidence_markdown"],
        config=TEST_CONFIG,
        code_commit="test-commit",
    )

    dataset = report["dataset"]
    assert dataset["dataset_manifest_version"] is None
    assert dataset["dataset_manifest_sha256"] is None
    assert dataset["dataset_id"] is None
    assert dataset["verification"] is None
    assert dataset["corpus_sha256_kind"] == "legacy_absolute_path_v1"
    assert dataset["corpus_sha256"] == report["corpus_inventory"]["corpus_sha256"]
    assert paths["evidence_json"].exists()
    assert report["artifact"]["promotion_status"] == "draft"


# --- strict --code-commit metadata semantics ---------------------------------


def test_cli_omitted_code_commit_uses_git_discovery(tmp_path, monkeypatch):
    sentinel = "a" * 40
    monkeypatch.setattr(
        "scripts.train_runtime_detector.read_git_commit", lambda: sentinel
    )
    corpus = build_corpus(tmp_path)
    evidence = tmp_path / "evidence"
    code = main(
        [
            "--input",
            *[str(item) for item in sorted(corpus.glob("*.jsonl"))],
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "8",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
        ]
    )
    assert code == 0
    payload = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    assert payload["code_commit"] == sentinel


def test_cli_empty_code_commit_is_not_replaced_by_git_discovery(tmp_path, monkeypatch):
    """An explicitly empty --code-commit must stay explicit, never become HEAD."""
    monkeypatch.setattr(
        "scripts.train_runtime_detector.read_git_commit", lambda: "f" * 40
    )
    corpus = build_corpus(tmp_path)
    evidence = tmp_path / "evidence"
    code = main(
        [
            "--input",
            *[str(item) for item in sorted(corpus.glob("*.jsonl"))],
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "8",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
            "--code-commit",
            "",
        ]
    )
    assert code == 0
    payload = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    assert payload["code_commit"] == ""
    assert payload["code_commit"] != "f" * 40
    assert payload["code_provenance"]["training_execution_commit"] == ""
    assert payload["code_provenance"]["artifact_source_commit"] is None


def test_cli_explicit_code_commit_is_recorded_exactly(tmp_path):
    marker = "explicit-commit-marker"
    corpus = build_corpus(tmp_path)
    evidence = tmp_path / "evidence"
    code = main(
        [
            "--input",
            *[str(item) for item in sorted(corpus.glob("*.jsonl"))],
            "--output-dir",
            str(tmp_path / "artifact"),
            "--evidence-dir",
            str(evidence),
            "--epochs",
            "3",
            "--batch-size",
            "8",
            "--learning-rate",
            "0.02",
            "--seed",
            "7",
            "--code-commit",
            marker,
        ]
    )
    assert code == 0
    payload = json.loads(
        (evidence / "runtime-detector-evaluation.json").read_text(encoding="utf-8")
    )
    assert payload["code_commit"] == marker
    assert payload["code_provenance"]["training_execution_commit"] == marker


def test_run_pipeline_preserves_an_explicit_empty_code_commit(tmp_path):
    """The API uses the same None-vs-explicit semantics as the CLI."""
    corpus = build_corpus(tmp_path)
    paths = training_run_paths(tmp_path)
    report = run_pipeline(
        input_paths=sorted(corpus.glob("*.jsonl")),
        output_dir=paths["output_dir"],
        evidence_json=paths["evidence_json"],
        evidence_markdown=paths["evidence_markdown"],
        config=TEST_CONFIG,
        code_commit="",
    )
    assert report["code_commit"] == ""
    assert report["code_provenance"]["training_execution_commit"] == ""
    assert report["code_provenance"]["artifact_source_commit"] is None
