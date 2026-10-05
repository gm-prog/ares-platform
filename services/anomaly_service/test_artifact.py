"""Phase 0.20 tests for the detector artifact contract and safe runtime loader.

Every test generates its own temporary weights with ``torch.save``; no binary
fixture is committed, and no test promotes the experimental ``2 -> 4 -> 1 -> 4 ->
2`` model or changes the runtime's not-ready behavior.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
import torch
from fastapi.testclient import TestClient

from services.anomaly_service import main as anomaly_main
from services.anomaly_service.artifact import (
    ARTIFACT_FORMAT_VERSION,
    DEFAULT_WEIGHTS_FILENAME,
    KNOWN_PROMOTION_STATUSES,
    PROMOTION_STATUS_APPROVED,
    RUNTIME_ARCHITECTURE,
    RUNTIME_FEATURE_ORDER,
    RUNTIME_THRESHOLD_RULE,
    SUPPORTED_MODEL_TYPES,
    ArtifactCompatibilityError,
    ArtifactError,
    ArtifactIntegrityError,
    ArtifactManifestError,
    ArtifactPromotionError,
    DetectorArtifactManifest,
    load_detector_artifact,
    load_manifest,
    sha256_file,
    verify_weights_sha256,
)
from services.anomaly_service.model import (
    AnomalyDetector,
    DetectorNotReadyError,
    MetricAutoencoder,
)
from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import FEATURE_ORDER, MetricVectorPayload
from scripts.validate_detector_artifact import (
    EXIT_INVALID,
    EXIT_UNREADABLE,
    EXIT_VALID,
    main as cli_main,
    validate_paths,
)

EXPERIMENTAL_ARCHITECTURE = [2, 4, 1, 4, 2]
NORMAL_VECTORS = [(10.0, 0.0), (12.0, 0.0), (14.0, 0.0)]


# --- fixtures and helpers ----------------------------------------------------


def _normalization() -> DetectorNormalization:
    return DetectorNormalization.fit_normal_vectors(NORMAL_VECTORS)


def _state_dict() -> dict[str, torch.Tensor]:
    model = MetricAutoencoder()
    model.eval()
    return {name: tensor.detach().clone() for name, tensor in model.state_dict().items()}


def _write_weights(
    tmp_path: Path,
    *,
    state_dict: dict[str, torch.Tensor] | None = None,
    name: str = DEFAULT_WEIGHTS_FILENAME,
    payload: Any = None,
) -> Path:
    path = tmp_path / name
    if payload is None:
        payload = _state_dict() if state_dict is None else state_dict
    torch.save(payload, path)
    return path


def _manifest_dict(weights_path: Path, **overrides: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "format_version": ARTIFACT_FORMAT_VERSION,
        "artifact_id": "ares-detector-2026-10-02",
        "model_type": "metric_autoencoder",
        "architecture": list(RUNTIME_ARCHITECTURE),
        "feature_order": list(RUNTIME_FEATURE_ORDER),
        "normalization": _normalization().to_dict(),
        "threshold_rule": dict(RUNTIME_THRESHOLD_RULE),
        "promotion_status": PROMOTION_STATUS_APPROVED,
        "training_provenance": {
            "source": "phase-0.11 experimental candidate cohort",
            "created_utc": "2026-10-02T00:00:00+00:00",
        },
        "weights_sha256": sha256_file(weights_path),
        "weights_file": weights_path.name,
    }
    values.update(overrides)
    return values


def _write_artifact_files(
    tmp_path: Path, **overrides: Any
) -> tuple[Path, Path, dict[str, torch.Tensor]]:
    """Write a valid weights file plus its manifest, and return both state dicts."""
    state = _state_dict()
    weights_path = _write_weights(tmp_path, state_dict=state)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest_dict(weights_path, **overrides), indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path, weights_path, state


def _write_artifact(tmp_path: Path, **overrides: Any) -> tuple[Path, Path]:
    """Write a valid weights file and a manifest derived from it."""
    manifest_path, weights_path, _ = _write_artifact_files(tmp_path, **overrides)
    return manifest_path, weights_path


@pytest.fixture
def restored_detector():
    """Yield the service singleton and always restore its not-ready state.

    ``reset_artifact()`` is self-contained: it drops the model, normalization,
    artifact manifest, and the model-dependent loss baseline, so no separate
    ``reset_baseline()`` compensation is needed.
    """
    yield anomaly_main.detector
    anomaly_main.detector.reset_artifact()


# --- contract constants ------------------------------------------------------


def test_runtime_architecture_constant_matches_the_runtime_model():
    model = MetricAutoencoder()
    dimensions = [
        model.encoder[0].in_features,
        model.encoder[0].out_features,
        model.encoder[2].out_features,
        model.decoder[0].out_features,
        model.decoder[2].out_features,
    ]
    assert tuple(dimensions) == RUNTIME_ARCHITECTURE == (2, 8, 2, 8, 2)


def test_experimental_architecture_is_not_the_runtime_architecture():
    assert EXPERIMENTAL_ARCHITECTURE != list(RUNTIME_ARCHITECTURE)
    with pytest.raises(ArtifactCompatibilityError):
        _manifest_from(
            architecture=EXPERIMENTAL_ARCHITECTURE, weights_sha256="0" * 64
        )


def _manifest_from(**overrides: Any) -> DetectorArtifactManifest:
    values: dict[str, Any] = {
        "format_version": ARTIFACT_FORMAT_VERSION,
        "artifact_id": "unit-test",
        "model_type": "metric_autoencoder",
        "architecture": list(RUNTIME_ARCHITECTURE),
        "feature_order": list(RUNTIME_FEATURE_ORDER),
        "normalization": _normalization().to_dict(),
        "threshold_rule": dict(RUNTIME_THRESHOLD_RULE),
        "promotion_status": PROMOTION_STATUS_APPROVED,
        "training_provenance": {
            "source": "unit-test",
            "created_utc": "2026-10-02T00:00:00+00:00",
        },
        "weights_sha256": "0" * 64,
    }
    values.update(overrides)
    return DetectorArtifactManifest.from_dict(values)


def test_feature_order_contract_matches_the_frozen_schema():
    assert list(RUNTIME_FEATURE_ORDER) == ["avg_latency_ms", "error_rate_pct"]
    assert list(FEATURE_ORDER) == list(RUNTIME_FEATURE_ORDER)
    assert RUNTIME_FEATURE_ORDER == tuple(FEATURE_ORDER)


def test_threshold_rule_contract_matches_the_runtime_detector():
    assert RUNTIME_THRESHOLD_RULE["kind"] == "dynamic_baseline"
    assert RUNTIME_THRESHOLD_RULE["warmup_samples"] == AnomalyDetector.WARMUP_SAMPLES
    assert (
        RUNTIME_THRESHOLD_RULE["fallback_threshold"]
        == AnomalyDetector.FALLBACK_THRESHOLD
    )
    assert RUNTIME_THRESHOLD_RULE["multiplier"] == 3.0


def test_manifest_round_trips_and_reuses_normalization_serialization():
    manifest = _manifest_from()
    payload = manifest.to_dict()
    assert payload["normalization"] == _normalization().to_dict()
    assert DetectorArtifactManifest.from_dict(payload) == manifest
    assert manifest.normalization == _normalization()


def test_safe_metadata_exposes_no_paths_or_provenance():
    metadata = _manifest_from().safe_metadata()
    assert set(metadata) == {
        "artifact_id",
        "format_version",
        "model_type",
        "architecture",
        "feature_order",
        "promotion_status",
        "weights_sha256",
    }
    assert "training_provenance" not in metadata
    assert "weights_file" not in metadata
    assert not any("/" in str(value) for value in metadata.values())


def test_known_promotion_statuses_are_explicit():
    assert PROMOTION_STATUS_APPROVED in KNOWN_PROMOTION_STATUSES
    assert SUPPORTED_MODEL_TYPES == ("metric_autoencoder",)


# --- valid artifact ----------------------------------------------------------


def test_valid_approved_artifact_loads_with_identical_weights(tmp_path: Path):
    manifest_path, weights_path, expected = _write_artifact_files(tmp_path)

    loaded = load_detector_artifact(manifest_path=manifest_path)

    assert loaded.manifest.promotion_status == PROMOTION_STATUS_APPROVED
    assert loaded.manifest.architecture == RUNTIME_ARCHITECTURE
    assert loaded.normalization == _normalization()
    assert loaded.model.training is False
    observed = loaded.model.state_dict()
    assert sorted(observed) == sorted(expected)
    for name, tensor in expected.items():
        assert torch.equal(observed[name], tensor)
    assert Path(loaded.weights_path) == weights_path


def test_valid_approved_artifact_serves_inference_through_the_detector(
    tmp_path: Path, restored_detector
):
    manifest_path, _ = _write_artifact(tmp_path)
    payload = MetricVectorPayload(avg_latency_ms=12.0, error_rate_pct=0.0)

    assert restored_detector.is_ready is False
    manifest = restored_detector.load_artifact(manifest_path=manifest_path)

    assert restored_detector.is_ready is True
    assert restored_detector.artifact_manifest == manifest
    response = restored_detector.detect(payload)
    assert response.root_cause in FEATURE_ORDER
    assert response.threshold == AnomalyDetector.FALLBACK_THRESHOLD  # warm-up


def test_normalization_from_manifest_drives_serving(tmp_path: Path, restored_detector):
    manifest_path, _ = _write_artifact(tmp_path)
    restored_detector.load_artifact(manifest_path=manifest_path)

    assert restored_detector.normalization == _normalization()
    assert restored_detector.normalization.transform_vector([12.0, 50.0]) == [0.0, 0.5]


def test_manifest_file_loader_matches_direct_dict_parsing(tmp_path: Path):
    manifest_path, weights_path = _write_artifact(tmp_path)
    from_file = load_manifest(manifest_path)
    from_dict = DetectorArtifactManifest.from_dict(
        json.loads(manifest_path.read_text(encoding="utf-8"))
    )
    assert from_file == from_dict
    assert from_file.weights_sha256 == sha256_file(weights_path)


def test_weights_hash_verification_accepts_matching_digest(tmp_path: Path):
    weights_path = _write_weights(tmp_path)
    verify_weights_sha256(weights_path, sha256_file(weights_path))


def test_custom_weights_filename_resolves_next_to_the_manifest(tmp_path: Path):
    state = _state_dict()
    weights_path = _write_weights(tmp_path, state_dict=state, name="model-v1.pt")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest_dict(weights_path, weights_file="model-v1.pt")),
        encoding="utf-8",
    )
    loaded = load_detector_artifact(manifest_path=manifest_path)
    assert Path(loaded.weights_path).name == "model-v1.pt"


def test_weights_outside_the_manifest_directory_are_not_resolved(tmp_path: Path):
    """Implicit resolution stays next to the manifest; elsewhere needs an explicit path."""
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    state = _state_dict()
    weights_path = _write_weights(elsewhere, state_dict=state, name="model-v1.pt")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest_dict(weights_path, weights_file="model-v1.pt")),
        encoding="utf-8",
    )
    with pytest.raises(ArtifactIntegrityError):
        load_detector_artifact(manifest_path=manifest_path)
    # An explicit path still works and is fully validated.
    loaded = load_detector_artifact(
        manifest_path=manifest_path, weights_path=weights_path
    )
    assert Path(loaded.weights_path) == weights_path


# --- rejection: manifest schema ---------------------------------------------


def test_missing_manifest_file_is_rejected(tmp_path: Path):
    with pytest.raises(ArtifactManifestError) as error:
        load_detector_artifact(manifest_path=tmp_path / "absent.json")
    assert error.value.category == "malformed_manifest"


def test_malformed_manifest_json_is_rejected(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


def test_manifest_must_be_a_json_object(tmp_path: Path):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


def test_unsupported_format_version_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(
        tmp_path, format_version=ARTIFACT_FORMAT_VERSION + 1
    )
    with pytest.raises(ArtifactManifestError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert "format_version" in str(error.value)


def test_missing_required_key_is_rejected(tmp_path: Path):
    weights_path = _write_weights(tmp_path)
    values = _manifest_dict(weights_path)
    del values["artifact_id"]
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(values), encoding="utf-8")
    with pytest.raises(ArtifactManifestError) as error:
        load_manifest(manifest_path)
    assert "artifact_id" in str(error.value)


def test_unknown_manifest_key_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, surprise="unexpected")
    with pytest.raises(ArtifactManifestError) as error:
        load_manifest(manifest_path)
    assert "unknown keys" in str(error.value)


def test_unsupported_model_type_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, model_type="gradient_booster")
    with pytest.raises(ArtifactCompatibilityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert "model_type" in str(error.value)


def test_invalid_provenance_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, training_provenance={})
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


def test_provenance_requires_a_timezone(tmp_path: Path):
    manifest_path, _ = _write_artifact(
        tmp_path,
        training_provenance={"source": "unit-test", "created_utc": "2026-10-02T00:00:00"},
    )
    with pytest.raises(ArtifactManifestError) as error:
        load_manifest(manifest_path)
    assert "timezone" in str(error.value)


def test_weights_file_must_be_a_plain_filename(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, weights_file="../elsewhere.pt")
    with pytest.raises(ArtifactManifestError) as error:
        load_manifest(manifest_path)
    assert "plain filename" in str(error.value)


def test_weights_sha256_must_be_lowercase_hex(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, weights_sha256="Z" * 64)
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


# --- rejection: compatibility ------------------------------------------------


def test_experimental_architecture_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, architecture=EXPERIMENTAL_ARCHITECTURE)
    with pytest.raises(ArtifactCompatibilityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "incompatible_artifact"
    assert "[2, 4, 1, 4, 2]" in str(error.value)
    assert str(list(RUNTIME_ARCHITECTURE)) in str(error.value)


def test_architecture_rejection_never_falls_back_to_a_partial_model(tmp_path: Path):
    """A rejected artifact must leave no model behind, matching or partially."""
    manifest_path, _ = _write_artifact(tmp_path, architecture=EXPERIMENTAL_ARCHITECTURE)
    detector = AnomalyDetector()
    with pytest.raises(ArtifactCompatibilityError):
        detector.load_artifact(manifest_path=manifest_path)
    assert detector.is_ready is False
    assert detector.artifact_manifest is None
    assert detector.normalization is None
    # The untouched prototype model keeps the runtime shape.
    assert detector.model.decoder[2].out_features == RUNTIME_ARCHITECTURE[-1]


def test_feature_order_mismatch_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(
        tmp_path, feature_order=["error_rate_pct", "avg_latency_ms"]
    )
    with pytest.raises(ArtifactCompatibilityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert "feature_order" in str(error.value)


def test_extra_feature_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(
        tmp_path,
        feature_order=["avg_latency_ms", "error_rate_pct", "request_rate_rps"],
    )
    with pytest.raises(ArtifactCompatibilityError):
        load_detector_artifact(manifest_path=manifest_path)


@pytest.mark.parametrize(
    "normalization",
    [
        # Unsupported normalization format version.
        {
            "format_version": 2,
            "feature_order": ["avg_latency_ms", "error_rate_pct"],
            "avg_latency_ms": {"mean": 12.0, "population_sd": 2.0},
            "error_rate_pct": {"divisor": 100.0},
        },
        # Error-rate divisor changed (feature domain is frozen at [0, 100]).
        {
            "format_version": 1,
            "feature_order": ["avg_latency_ms", "error_rate_pct"],
            "avg_latency_ms": {"mean": 12.0, "population_sd": 2.0},
            "error_rate_pct": {"divisor": 1.0},
        },
        # Non-positive scale.
        {
            "format_version": 1,
            "feature_order": ["avg_latency_ms", "error_rate_pct"],
            "avg_latency_ms": {"mean": 12.0, "population_sd": 0.0},
            "error_rate_pct": {"divisor": 100.0},
        },
        # Latency parameters missing entirely.
        {
            "format_version": 1,
            "feature_order": ["avg_latency_ms", "error_rate_pct"],
            "error_rate_pct": {"divisor": 100.0},
        },
        # Normalization feature order disagrees with the contract.
        {
            "format_version": 1,
            "feature_order": ["error_rate_pct", "avg_latency_ms"],
            "avg_latency_ms": {"mean": 12.0, "population_sd": 2.0},
            "error_rate_pct": {"divisor": 100.0},
        },
    ],
)
def test_invalid_normalization_is_rejected(tmp_path: Path, normalization: dict):
    manifest_path, _ = _write_artifact(tmp_path, normalization=normalization)
    with pytest.raises((ArtifactCompatibilityError, ArtifactManifestError)):
        load_detector_artifact(manifest_path=manifest_path)


def test_non_object_normalization_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, normalization="z-score")
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


def test_threshold_rule_mismatch_is_rejected(tmp_path: Path):
    rule = dict(RUNTIME_THRESHOLD_RULE, multiplier=2.0)
    manifest_path, _ = _write_artifact(tmp_path, threshold_rule=rule)
    with pytest.raises(ArtifactCompatibilityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert "threshold_rule" in str(error.value)


def test_missing_threshold_rule_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, threshold_rule={})
    with pytest.raises(ArtifactManifestError):
        load_manifest(manifest_path)


# --- rejection: integrity ----------------------------------------------------


def test_weights_hash_mismatch_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, weights_sha256="0" * 64)
    with pytest.raises(ArtifactIntegrityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "integrity_failure"
    assert "mismatch" in str(error.value)


def test_tampered_weights_after_manifest_creation_are_rejected(tmp_path: Path):
    manifest_path, weights_path, tampered = _write_artifact_files(tmp_path)
    first = next(iter(tampered))
    tampered[first] = torch.zeros_like(tampered[first])
    torch.save(tampered, weights_path)

    with pytest.raises(ArtifactIntegrityError):
        load_detector_artifact(manifest_path=manifest_path)


def test_missing_weights_file_is_rejected(tmp_path: Path):
    manifest_path, weights_path = _write_artifact(tmp_path)
    weights_path.unlink()
    with pytest.raises(ArtifactIntegrityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert "not found" in str(error.value)


def test_corrupt_weights_file_is_rejected(tmp_path: Path):
    weights_path = tmp_path / DEFAULT_WEIGHTS_FILENAME
    weights_path.write_bytes(b"this is not a torch state dict")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(
        json.dumps(_manifest_dict(weights_path)), encoding="utf-8"
    )
    with pytest.raises(ArtifactIntegrityError):
        load_detector_artifact(manifest_path=manifest_path)


def test_wrapped_weights_payload_is_rejected(tmp_path: Path):
    """The contract is a raw state dict; a wrapper object is not one."""
    weights_path = _write_weights(
        tmp_path, payload={"architecture": list(RUNTIME_ARCHITECTURE), "state_dict": {}}
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_dict(weights_path)), encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_detector_artifact(manifest_path=manifest_path)


def test_state_dict_with_incompatible_shapes_is_rejected(tmp_path: Path):
    experimental = torch.nn.Sequential(
        torch.nn.Linear(2, 4), torch.nn.ReLU(), torch.nn.Linear(4, 1)
    )
    weights_path = _write_weights(
        tmp_path,
        payload={
            "encoder.0.weight": experimental[0].weight.detach().clone(),
            "encoder.0.bias": experimental[0].bias.detach().clone(),
        },
    )
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_dict(weights_path)), encoding="utf-8")
    with pytest.raises(ArtifactCompatibilityError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "incompatible_artifact"


def test_state_dict_with_missing_keys_is_rejected(tmp_path: Path):
    partial = _state_dict()
    del partial["decoder.2.weight"]
    weights_path = _write_weights(tmp_path, state_dict=partial)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_dict(weights_path)), encoding="utf-8")
    with pytest.raises(ArtifactCompatibilityError):
        load_detector_artifact(manifest_path=manifest_path)


def test_state_dict_with_non_finite_values_is_rejected(tmp_path: Path):
    broken = _state_dict()
    first = next(iter(broken))
    broken[first] = torch.full_like(broken[first], float("nan"))
    weights_path = _write_weights(tmp_path, state_dict=broken)
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_dict(weights_path)), encoding="utf-8")
    with pytest.raises(ArtifactIntegrityError):
        load_detector_artifact(manifest_path=manifest_path)


def test_weights_sha256_verification_rejects_missing_file(tmp_path: Path):
    with pytest.raises(ArtifactIntegrityError):
        verify_weights_sha256(tmp_path / "absent.pt", "0" * 64)


# --- rejection: promotion ----------------------------------------------------


@pytest.mark.parametrize("status", ["draft", "candidate", "rejected"])
def test_unapproved_artifact_is_rejected(tmp_path: Path, status: str):
    manifest_path, _ = _write_artifact(tmp_path, promotion_status=status)
    with pytest.raises(ArtifactPromotionError) as error:
        load_detector_artifact(manifest_path=manifest_path)
    assert error.value.category == "unapproved_artifact"
    assert status in str(error.value)


def test_unknown_promotion_status_is_rejected(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, promotion_status="promoted")
    with pytest.raises(ArtifactPromotionError):
        load_detector_artifact(manifest_path=manifest_path)


def test_unapproved_artifact_is_rejected_before_weights_are_read(tmp_path: Path):
    """Approval is checked before the weights bytes: missing weights still 403/deny."""
    manifest_path, weights_path = _write_artifact(tmp_path, promotion_status="draft")
    weights_path.unlink()
    with pytest.raises(ArtifactPromotionError):
        load_detector_artifact(manifest_path=manifest_path)


def test_allow_unapproved_inspection_still_cannot_serve_via_detector(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, promotion_status="candidate")
    loaded = load_detector_artifact(manifest_path=manifest_path, require_approved=False)
    assert loaded.manifest.promotion_status == "candidate"

    detector = AnomalyDetector()
    with pytest.raises(ArtifactPromotionError):
        detector.load_artifact(manifest_path=manifest_path)
    assert detector.is_ready is False


# --- detector state machine --------------------------------------------------


def test_detector_never_auto_loads_an_artifact(tmp_path: Path):
    """Nothing loads unless a caller names the manifest explicitly."""
    detector = AnomalyDetector()
    assert detector.is_ready is False
    assert detector.artifact_manifest is None
    assert detector.status() == {"ready": False, "artifact": None}


def test_failed_load_never_marks_the_detector_ready(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, architecture=EXPERIMENTAL_ARCHITECTURE)
    detector = AnomalyDetector()
    with pytest.raises(ArtifactError):
        detector.load_artifact(manifest_path=manifest_path)
    assert detector.is_ready is False
    assert detector.normalization is None
    assert detector.artifact_manifest is None


def test_failed_reload_fails_closed_instead_of_serving_stale_weights(tmp_path: Path):
    good_manifest, _ = _write_artifact(tmp_path)
    bad_dir = tmp_path / "bad"
    bad_dir.mkdir()
    bad_manifest, _ = _write_artifact(bad_dir, promotion_status="draft")

    detector = AnomalyDetector()
    detector.load_artifact(manifest_path=good_manifest)
    assert detector.is_ready is True

    with pytest.raises(ArtifactPromotionError):
        detector.load_artifact(manifest_path=bad_manifest)
    assert detector.is_ready is False
    assert detector.artifact_manifest is None
    assert detector.status() == {"ready": False, "artifact": None}


def test_successful_load_resets_baseline_state(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path)
    detector = AnomalyDetector()
    detector.baseline_losses.extend([0.1, 0.2])
    detector.load_artifact(manifest_path=manifest_path)
    assert list(detector.baseline_losses) == []


def test_detector_status_reports_safe_artifact_metadata(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path)
    detector = AnomalyDetector()
    detector.load_artifact(manifest_path=manifest_path)

    status = detector.status()
    assert status["ready"] is True
    assert status["artifact"]["artifact_id"] == "ares-detector-2026-10-02"
    assert status["artifact"]["format_version"] == ARTIFACT_FORMAT_VERSION
    assert status["artifact"]["model_type"] == "metric_autoencoder"
    assert status["artifact"]["architecture"] == list(RUNTIME_ARCHITECTURE)
    assert status["artifact"]["weights_sha256"] == sha256_file(manifest_path.parent / DEFAULT_WEIGHTS_FILENAME)
    # No filesystem paths or provenance payloads may leak.
    rendered = json.dumps(status)
    assert str(tmp_path) not in rendered
    assert ".pt" not in rendered
    assert "training_provenance" not in rendered


def test_reset_artifact_returns_detector_to_not_ready(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path)
    detector = AnomalyDetector()
    detector.load_artifact(manifest_path=manifest_path)
    detector.reset_artifact()
    assert detector.is_ready is False
    assert detector.status() == {"ready": False, "artifact": None}


def test_reset_artifact_alone_clears_all_artifact_dependent_state(tmp_path: Path):
    """reset_artifact() must restore the freshly-constructed runtime state.

    The process-local loss baseline is model-dependent state, so a reset that
    drops the artifact must clear it too - without the caller having to invoke
    reset_baseline() separately.
    """
    manifest_path, _ = _write_artifact(tmp_path)
    detector = AnomalyDetector()
    payload = MetricVectorPayload(avg_latency_ms=12.0, error_rate_pct=0.0)

    detector.load_artifact(manifest_path=manifest_path)
    assert detector.is_ready is True
    for _ in range(5):
        detector.detect(payload)  # sub-threshold losses accumulate in the baseline
    assert len(detector.baseline_losses) > 0
    assert detector.normalization is not None

    detector.reset_artifact()  # deliberately no reset_baseline() call

    assert detector.is_ready is False
    assert detector.normalization is None
    assert detector.artifact_manifest is None
    assert list(detector.baseline_losses) == []
    assert detector.status() == {"ready": False, "artifact": None}

    # The reset model is a fresh runtime-architecture model, not the loaded one.
    assert isinstance(detector.model, MetricAutoencoder)
    dimensions = [
        detector.model.encoder[0].in_features,
        detector.model.encoder[0].out_features,
        detector.model.encoder[2].out_features,
        detector.model.decoder[0].out_features,
        detector.model.decoder[2].out_features,
    ]
    assert tuple(dimensions) == RUNTIME_ARCHITECTURE == (2, 8, 2, 8, 2)

    # A fully reset detector serves nothing.
    with pytest.raises(DetectorNotReadyError):
        detector.detect(payload)
    assert list(detector.baseline_losses) == []


# --- service behavior --------------------------------------------------------


def test_service_reports_not_ready_without_a_configured_artifact(restored_detector):
    client = TestClient(anomaly_main.app)

    response = client.post(
        "/api/v1/detect", json={"avg_latency_ms": 12.0, "error_rate_pct": 0.0}
    )
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "detector_not_ready"

    status_response = client.get("/api/v1/detector/status")
    assert status_response.status_code == 200
    assert status_response.json() == {"ready": False, "artifact": None}


def test_service_remains_not_ready_after_a_rejected_artifact(
    tmp_path: Path, restored_detector
):
    manifest_path, _ = _write_artifact(tmp_path, architecture=EXPERIMENTAL_ARCHITECTURE)
    client = TestClient(anomaly_main.app)
    with pytest.raises(ArtifactCompatibilityError):
        restored_detector.load_artifact(manifest_path=manifest_path)

    response = client.post(
        "/api/v1/detect", json={"avg_latency_ms": 12.0, "error_rate_pct": 0.0}
    )
    assert response.status_code == 503
    assert client.get("/api/v1/detector/status").json()["ready"] is False


def test_status_endpoint_exposes_metadata_after_an_approved_load(
    tmp_path: Path, restored_detector
):
    manifest_path, _ = _write_artifact(tmp_path)
    restored_detector.load_artifact(manifest_path=manifest_path)
    client = TestClient(anomaly_main.app)

    body = client.get("/api/v1/detector/status").json()
    assert body["ready"] is True
    assert body["artifact"]["artifact_id"] == "ares-detector-2026-10-02"
    assert body["artifact"]["model_type"] == "metric_autoencoder"
    assert str(tmp_path) not in json.dumps(body)
    # Inference is now served by the loaded artifact.
    detect = client.post(
        "/api/v1/detect", json={"avg_latency_ms": 12.0, "error_rate_pct": 0.0}
    )
    assert detect.status_code == 200


def test_detect_response_shape_is_unchanged(restored_detector):
    client = TestClient(anomaly_main.app)
    restored_detector.is_ready = True
    restored_detector.normalization = _normalization()
    response = client.post(
        "/api/v1/detect", json={"avg_latency_ms": 12.0, "error_rate_pct": 0.0}
    )
    assert response.status_code == 200
    assert set(response.json()) == {
        "reconstruction_loss",
        "threshold",
        "anomaly_score",
        "is_anomaly",
        "root_cause",
        "feature_losses",
    }


# --- validation CLI ----------------------------------------------------------


def test_cli_accepts_a_valid_approved_artifact(tmp_path: Path, capsys):
    manifest_path, _ = _write_artifact(tmp_path)
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_VALID
    assert json.loads(capsys.readouterr().out)["valid"] is True


def test_cli_accepts_an_explicit_weights_path(tmp_path: Path, capsys):
    manifest_path, weights_path = _write_artifact(tmp_path)
    code = cli_main(
        ["--manifest", str(manifest_path), "--weights", str(weights_path)]
    )
    assert code == EXIT_VALID
    assert json.loads(capsys.readouterr().out)["valid"] is True


def test_cli_rejects_an_unapproved_artifact_and_allows_inspection(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, promotion_status="candidate")
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_INVALID
    assert (
        cli_main(["--manifest", str(manifest_path), "--allow-unapproved"]) == EXIT_VALID
    )


def test_cli_returns_unreadable_exit_code_for_a_missing_manifest(tmp_path: Path):
    assert cli_main(["--manifest", str(tmp_path / "absent.json")]) == EXIT_UNREADABLE


@pytest.mark.parametrize(
    "overrides,expected_category",
    [
        ({"architecture": EXPERIMENTAL_ARCHITECTURE}, "incompatible_artifact"),
        ({"feature_order": ["error_rate_pct", "avg_latency_ms"]}, "incompatible_artifact"),
        ({"threshold_rule": dict(RUNTIME_THRESHOLD_RULE, multiplier=1.0)}, "incompatible_artifact"),
        ({"promotion_status": "draft"}, "unapproved_artifact"),
        ({"weights_sha256": "1" * 64}, "integrity_failure"),
    ],
)
def test_cli_reports_each_rejection_category(
    tmp_path: Path, overrides: dict, expected_category: str, capsys
):
    manifest_path, _ = _write_artifact(tmp_path, **overrides)
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_INVALID
    report = json.loads(capsys.readouterr().err)
    assert report["valid"] is False
    assert report["category"] == expected_category


def test_cli_reports_malformed_manifest(tmp_path: Path, capsys):
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text("not json at all", encoding="utf-8")
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_INVALID
    assert json.loads(capsys.readouterr().err)["category"] == "malformed_manifest"


def test_cli_reports_corrupt_weights(tmp_path: Path, capsys):
    weights_path = tmp_path / DEFAULT_WEIGHTS_FILENAME
    weights_path.write_bytes(b"garbage")
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest_dict(weights_path)), encoding="utf-8")
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_INVALID
    assert json.loads(capsys.readouterr().err)["category"] == "integrity_failure"


def test_cli_reports_missing_weights_as_unreadable(tmp_path: Path, capsys):
    manifest_path, weights_path = _write_artifact(tmp_path)
    weights_path.unlink()
    # A missing weights file is an integrity failure (exit 1) once the manifest
    # itself is readable; only an unreadable manifest exits 2.
    assert cli_main(["--manifest", str(manifest_path)]) == EXIT_INVALID
    assert json.loads(capsys.readouterr().err)["category"] == "integrity_failure"


def test_validate_paths_never_raises_for_invalid_artifacts(tmp_path: Path):
    manifest_path, _ = _write_artifact(tmp_path, architecture=EXPERIMENTAL_ARCHITECTURE)
    report = validate_paths(manifest_path=manifest_path)
    assert report["valid"] is False
    assert report["category"] == "incompatible_artifact"
    assert report["error"]


def test_cli_exit_codes_propagate_through_a_subprocess(tmp_path: Path):
    import subprocess
    import sys

    manifest_path, _ = _write_artifact(tmp_path, promotion_status="draft")
    completed = subprocess.run(
        [
            sys.executable,
            "scripts/validate_detector_artifact.py",
            "--manifest",
            str(manifest_path),
        ],
        capture_output=True,
        text=True,
    )
    assert completed.returncode == EXIT_INVALID
    assert json.loads(completed.stderr)["category"] == "unapproved_artifact"


# --- integrity of the contract itself ---------------------------------------


def test_artifact_module_never_writes_or_commits_weights(tmp_path: Path):
    """The loader is read-only: it must not create files next to an artifact."""
    manifest_path, weights_path = _write_artifact(tmp_path)
    before = sorted(path.name for path in tmp_path.iterdir())
    load_detector_artifact(manifest_path=manifest_path)
    after = sorted(path.name for path in tmp_path.iterdir())
    assert before == after


def test_manifest_hash_of_weights_is_sha256_of_file_bytes(tmp_path: Path):
    manifest_path, weights_path = _write_artifact(tmp_path)
    manifest = load_manifest(manifest_path)
    expected = hashlib.sha256(weights_path.read_bytes()).hexdigest()
    assert manifest.weights_sha256 == expected



def test_threshold_contract_freezes_the_baseline_window_bound():
    assert RUNTIME_THRESHOLD_RULE["max_observations"] == 1000
    detector = AnomalyDetector()
    assert detector.baseline_losses.maxlen == RUNTIME_THRESHOLD_RULE["max_observations"]


def test_reset_artifact_replaces_the_loaded_model(tmp_path: Path, restored_detector):
    manifest_path, _ = _write_artifact(tmp_path)
    restored_detector.load_artifact(manifest_path=manifest_path)
    loaded_model = restored_detector.model
    restored_detector.reset_artifact()
    assert restored_detector.model is not loaded_model
    assert restored_detector.is_ready is False
    assert restored_detector.normalization is None
    assert restored_detector.artifact_manifest is None
