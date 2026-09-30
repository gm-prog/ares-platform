import pytest
from fastapi.testclient import TestClient

from services.anomaly_service import main as anomaly_main
from services.anomaly_service.model import AnomalyDetector
from services.anomaly_service.schemas import FEATURE_ORDER, MetricVectorPayload


@pytest.fixture
def detector():
    return AnomalyDetector()


@pytest.fixture
def client():
    anomaly_main.detector.reset_baseline()
    return TestClient(anomaly_main.app)


def payload(**overrides):
    values = {
        "cpu_usage_pct": 15.0,
        "latency_ms": 45.0,
        "error_rate_pct": 0.01,
        "packet_loss_pct": 0.0,
    }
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


def test_nominal_detection_and_response_contract(client):
    response = client.post("/api/v1/detect", json=payload())

    assert response.status_code == 200
    data = response.json()
    assert set(data) == {
        "reconstruction_loss",
        "threshold",
        "anomaly_score",
        "is_anomaly",
        "root_cause",
        "feature_losses",
    }
    assert set(data["feature_losses"]) == set(FEATURE_ORDER)


def test_metric_normalization_uses_canonical_feature_order():
    metric_payload = MetricVectorPayload(
        cpu_usage_pct=50.0,
        latency_ms=250.0,
        error_rate_pct=10.0,
        packet_loss_pct=3.0,
    )

    assert metric_payload.to_vector() == [0.5, 0.25, 0.1, 0.03]


@pytest.mark.parametrize(
    "invalid_values",
    [
        {"cpu_usage_pct": 150.0},
        {"packet_loss_pct": -1.0},
    ],
)
def test_invalid_metric_input_returns_422(client, invalid_values):
    response = client.post("/api/v1/detect", json=payload(**invalid_values))
    assert response.status_code == 422


@pytest.mark.parametrize("dominant_feature", FEATURE_ORDER)
def test_each_feature_can_be_the_root_cause(
    detector, monkeypatch, dominant_feature
):
    offsets = [1.0 if feature == dominant_feature else 0.0 for feature in FEATURE_ORDER]
    set_reconstruction_offsets(detector, monkeypatch, offsets)

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.root_cause == dominant_feature
    assert result.feature_losses.model_dump()[dominant_feature] == pytest.approx(1.0)


def test_packet_loss_can_be_the_root_cause(detector, monkeypatch):
    set_reconstruction_offsets(detector, monkeypatch, [0.0, 0.0, 0.0, 1.0])

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.root_cause == "packet_loss_pct"


def test_api_uses_the_canonical_detector(detector, monkeypatch, client):
    set_reconstruction_offsets(detector, monkeypatch, [0.0, 0.0, 0.0, 1.0])
    metric_payload = MetricVectorPayload(**payload())
    expected = detector.detect(metric_payload).model_dump()
    detector.reset_baseline()
    monkeypatch.setattr(anomaly_main, "detector", detector)

    response = client.post("/api/v1/detect", json=payload())

    assert response.status_code == 200
    assert response.json() == expected


def test_warmup_uses_fallback_without_mutating_baseline(detector):
    detector.baseline_losses.extend([0.1] * (detector.WARMUP_SAMPLES - 1))
    before = list(detector.baseline_losses)

    assert detector.calculate_dynamic_threshold() == detector.FALLBACK_THRESHOLD
    assert list(detector.baseline_losses) == before


def test_normal_observation_enters_baseline_during_warmup(
    detector, monkeypatch
):
    set_reconstruction_offsets(detector, monkeypatch, [0.0] * len(FEATURE_ORDER))
    detector.baseline_losses.extend([0.1] * (detector.WARMUP_SAMPLES - 1))

    result = detector.detect(MetricVectorPayload(**payload()))

    assert result.threshold == detector.FALLBACK_THRESHOLD
    assert len(detector.baseline_losses) == detector.WARMUP_SAMPLES
    assert detector.baseline_losses[-1] == 0.0


def test_anomaly_does_not_contaminate_baseline(detector, monkeypatch):
    set_reconstruction_offsets(detector, monkeypatch, [2.0, 0.0, 0.0, 0.0])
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

    first = detector.calculate_dynamic_threshold()
    second = detector.calculate_dynamic_threshold()

    assert first == second
    assert list(detector.baseline_losses) == before


def test_repeated_inference_is_deterministic_when_state_is_unchanged(
    detector, monkeypatch
):
    set_reconstruction_offsets(detector, monkeypatch, [2.0, 0.0, 0.0, 0.0])
    detector.baseline_losses.extend([0.01] * detector.WARMUP_SAMPLES)
    metric_payload = MetricVectorPayload(**payload())

    first = detector.detect(metric_payload)
    second = detector.detect(metric_payload)

    assert first == second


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
