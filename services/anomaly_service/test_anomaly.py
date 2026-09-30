import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from services.anomaly_service import main as anomaly_main
from services.anomaly_service.model import (
    AnomalyDetector,
    DetectorNotReadyError,
)
from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import FEATURE_ORDER, MetricVectorPayload


@pytest.fixture
def detector():
    # Unit tests exercise inference math with a deterministic stand-in readiness
    # state; the service singleton remains unready without trained weights.
    instance = AnomalyDetector()
    instance.is_ready = True
    instance.normalization = DetectorNormalization(0.0, 1.0)
    return instance


@pytest.fixture
def client():
    anomaly_main.detector.reset_baseline()
    anomaly_main.detector.is_ready = False
    return TestClient(anomaly_main.app)


def payload(**overrides):
    values = {"avg_latency_ms": 45.0, "error_rate_pct": 0.01}
    values.update(overrides)
    return values


def set_reconstruction_offsets(detector, monkeypatch, offsets):
    def reconstruct(metrics):
        return metrics + metrics.new_tensor([offsets])

    monkeypatch.setattr(detector.model, "forward", reconstruct)


def test_anomaly_healthz(client):
    response = client.get("/healthz")
    assert response.status_code == 200
    assert response.json()["service"] == "anomaly_service"


def test_detector_schema_accepts_exactly_two_selected_features():
    metric_payload = MetricVectorPayload(**payload())

    assert metric_payload.to_vector() == [45.0, 0.01]
    assert FEATURE_ORDER == ("avg_latency_ms", "error_rate_pct")


@pytest.mark.parametrize("missing", ["avg_latency_ms", "error_rate_pct"])
def test_detector_schema_rejects_missing_selected_feature(missing):
    values = payload()
    values.pop(missing)

    with pytest.raises(ValidationError):
        MetricVectorPayload(**values)


@pytest.mark.parametrize(
    "extra",
    [
        {"packet_loss_pct": 0.0},
        {"cpu_usage_pct": 15.0},
        {"request_rate_rps": 4.0},
        {"unrelated": 1.0},
    ],
)
def test_detector_schema_rejects_non_contract_fields(extra):
    with pytest.raises(ValidationError):
        MetricVectorPayload(**(payload() | extra))


@pytest.mark.parametrize(
    "invalid_values",
    [
        {"avg_latency_ms": -1.0},
        {"error_rate_pct": 100.1},
    ],
)
def test_detector_schema_rejects_out_of_domain_values(invalid_values):
    with pytest.raises(ValidationError):
        MetricVectorPayload(**payload(**invalid_values))


def test_model_dimensions_match_frozen_contract(detector):
    assert detector.model.encoder[0].in_features == 2
    assert detector.model.decoder[-1].out_features == 2


@pytest.mark.parametrize("dominant_feature", FEATURE_ORDER)
def test_each_detector_feature_can_be_the_root_cause(
    detector, monkeypatch, dominant_feature
):
    offsets = [1.0 if feature == dominant_feature else 0.0 for feature in FEATURE_ORDER]
    set_reconstruction_offsets(detector, monkeypatch, offsets)

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.root_cause == dominant_feature
    assert set(result.feature_losses.model_dump()) == set(FEATURE_ORDER)
    assert result.feature_losses.model_dump()[dominant_feature] == pytest.approx(1.0)


def test_untrained_api_returns_machine_readable_not_ready(client, monkeypatch):
    def unexpected_inference(_payload):
        pytest.fail("untrained detector must not run inference")

    monkeypatch.setattr(anomaly_main.detector, "detect", unexpected_inference)
    response = client.post("/api/v1/detect", json=payload())

    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "detector_not_ready"


def test_direct_untrained_inference_is_rejected():
    with pytest.raises(DetectorNotReadyError):
        AnomalyDetector().detect(MetricVectorPayload(**payload()))


def test_warmup_uses_fallback_without_mutating_baseline(detector):
    detector.baseline_losses.extend([0.1] * (detector.WARMUP_SAMPLES - 1))
    before = list(detector.baseline_losses)

    assert detector.calculate_dynamic_threshold() == detector.FALLBACK_THRESHOLD
    assert list(detector.baseline_losses) == before


def test_normal_observation_enters_baseline_during_warmup(detector, monkeypatch):
    set_reconstruction_offsets(detector, monkeypatch, [0.0] * len(FEATURE_ORDER))
    detector.baseline_losses.extend([0.1] * (detector.WARMUP_SAMPLES - 1))

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.threshold == detector.FALLBACK_THRESHOLD
    assert len(detector.baseline_losses) == detector.WARMUP_SAMPLES
    assert detector.baseline_losses[-1] == 0.0


def test_anomaly_does_not_contaminate_baseline(detector, monkeypatch):
    set_reconstruction_offsets(detector, monkeypatch, [2.0, 0.0])
    detector.baseline_losses.extend([0.01] * detector.WARMUP_SAMPLES)
    before = list(detector.baseline_losses)

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.is_anomaly
    assert list(detector.baseline_losses) == before


def test_threshold_is_reproducible_without_mutating_baseline(detector):
    detector.baseline_losses.extend(
        [0.01 * value for value in range(1, detector.WARMUP_SAMPLES + 1)]
    )
    before = list(detector.baseline_losses)

    assert detector.calculate_dynamic_threshold() == detector.calculate_dynamic_threshold()
    assert list(detector.baseline_losses) == before


def test_repeated_inference_is_deterministic_when_state_is_unchanged(
    detector, monkeypatch
):
    set_reconstruction_offsets(detector, monkeypatch, [2.0, 0.0])
    detector.baseline_losses.extend([0.01] * detector.WARMUP_SAMPLES)
    metric_payload = MetricVectorPayload(**payload())

    assert detector.detect(metric_payload) == detector.detect(metric_payload)


def test_baseline_starts_empty_and_reset_restores_warmup(detector):
    assert list(detector.baseline_losses) == []
    detector.baseline_losses.extend([0.2] * detector.WARMUP_SAMPLES)
    before_reset_threshold = detector.calculate_dynamic_threshold()

    detector.reset_baseline()

    assert list(detector.baseline_losses) == []
    assert detector.calculate_dynamic_threshold() == detector.FALLBACK_THRESHOLD
    assert before_reset_threshold != detector.FALLBACK_THRESHOLD

    reinitialized = AnomalyDetector()
    assert list(reinitialized.baseline_losses) == []
