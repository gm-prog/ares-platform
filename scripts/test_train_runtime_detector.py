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
    DEFAULT_EPOCHS,
    DEFAULT_LEARNING_RATE,
    DEFAULT_SEED,
    DataError,
    RuntimeThresholdReplay,
    TrainConfig,
    TrainingError,
    assert_output_dir_untracked,
    main,
    read_git_commit,
    run_pipeline,
    train_runtime_autoencoder,
)
from services.anomaly_service.artifact import (
    ARTIFACT_FORMAT_VERSION,
    RUNTIME_ARCHITECTURE,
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
    for section in ("Configuration", "Corpus inventory", "Aggregate", "Limitations"):
        assert section in text
    assert set(report["answers"]) == {
        "A_normal_data_used",
        "B_source_distribution",
        "C_held_out_reconstruction",
        "D_phase_behavior",
        "E_advantage_vs_baseline",
        "F_repetition_across_runs",
        "G_workload_confounding",
    }
    for fold in report["folds"]:
        for method in ("autoencoder", "mean_vector_baseline"):
            streams = fold["runtime_policy"]["streams"][method]
            assert streams["degraded"]["n"] == 6
            assert streams["recovery"]["n"] == 6
            assert streams["validation_normal"]["by_source"]
            assert "true_positives" in streams["degraded"]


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
