import math

import pytest

from services.anomaly_service.model import AnomalyDetector
from services.anomaly_service.normalization import DetectorNormalization
from services.anomaly_service.schemas import MetricVectorPayload


def test_zero_normal_error_rate_is_valid_and_remains_a_one_sided_signal():
    normalization = DetectorNormalization.fit_normal_vectors(
        [(10.0, 0.0), (14.0, 0.0), (18.0, 0.0)]
    )

    assert normalization.transform_vector((14.0, 0.0)) == [0.0, 0.0]
    assert normalization.transform_vector((14.0, 5.0)) == [0.0, 0.05]


def test_latency_normalization_is_deterministic_and_serializable():
    vectors = [(10.0, 0.0), (12.0, 0.0), (14.0, 0.0)]
    first = DetectorNormalization.fit_normal_vectors(vectors)
    second = DetectorNormalization.fit_normal_vectors(vectors)

    assert first == second
    assert first.transform_vector((12.0, 0.0)) == [0.0, 0.0]
    assert DetectorNormalization.from_dict(first.to_dict()) == first


def test_training_and_detector_serving_use_identical_transform(monkeypatch):
    normalization = DetectorNormalization.fit_normal_vectors(
        [(10.0, 0.0), (14.0, 0.0)]
    )
    detector = AnomalyDetector()
    detector.is_ready = True
    detector.normalization = normalization
    observed_model_input = []

    def capture_input(tensor):
        observed_model_input.extend(tensor[0].tolist())
        return tensor

    monkeypatch.setattr(detector.model, "forward", capture_input)
    payload = MetricVectorPayload(avg_latency_ms=12.0, error_rate_pct=25.0)
    expected = normalization.transform_vector(payload.to_vector())

    detector.detect(payload)

    assert observed_model_input == expected


def test_normalizer_fit_uses_only_explicit_normal_candidates(tmp_path):
    from scripts.payment_telemetry import TelemetryObservation
    from scripts.prepare_training_data import prepare

    def observation(timestamp, phase, latency):
        return TelemetryObservation(
            timestamp=timestamp,
            service="payment_service",
            window_seconds=1.0,
            request_count=10,
            error_count=0,
            error_rate_pct=0.0,
            avg_latency_ms=latency,
            avg_success_latency_ms=latency,
            avg_error_latency_ms=None,
            cpu_usage_pct=None,
            packet_loss_pct=None,
            fault_latency_ms=0.0,
            fault_error_rate_pct=0.0,
            detector_evaluated=False,
            detector_result=None,
            detector_skip_reason="not evaluated",
            experiment_phase=phase,
        )

    source = tmp_path / "phases.jsonl"
    rows = [
        observation("2026-10-01T00:00:00+00:00", "normal", 10.0),
        observation("2026-10-01T00:00:01+00:00", "normal", 14.0),
        observation("2026-10-01T00:00:02+00:00", "degraded", 500.0),
        observation("2026-10-01T00:00:03+00:00", "recovery", 20.0),
    ]
    source.write_text("".join(row.model_dump_json() + "\n" for row in rows), encoding="utf-8")

    prepared = prepare([source])

    assert len(prepared.normal_rows) == 2
    assert prepared.normalization is not None
    assert prepared.normalization.latency_mean_ms == 12.0
    assert prepared.normalization.latency_population_sd_ms == 2.0


@pytest.mark.parametrize(
    "vectors",
    [
        [],
        [(10.0, 0.0)],
        [(10.0, 0.0), (10.0, 0.0)],
        [(math.inf, 0.0), (12.0, 0.0)],
        [(-1.0, 0.0), (12.0, 0.0)],
    ],
)
def test_invalid_or_degenerate_fit_data_fails_safely(vectors):
    with pytest.raises(ValueError):
        DetectorNormalization.fit_normal_vectors(vectors)


@pytest.mark.parametrize("vector", [(10.0, 101.0), (10.0, math.nan), (10.0,)])
def test_invalid_transform_input_fails_safely(vector):
    normalization = DetectorNormalization(12.0, 2.0)

    with pytest.raises(ValueError):
        normalization.transform_vector(vector)


def test_loaded_degenerate_or_wrong_order_parameters_are_rejected():
    values = {
        "format_version": 1,
        "feature_order": ["avg_latency_ms", "error_rate_pct"],
        "avg_latency_ms": {"mean": 12.0, "population_sd": 0.0},
        "error_rate_pct": {"divisor": 100.0},
    }

    with pytest.raises(ValueError):
        DetectorNormalization.from_dict(values)

    with pytest.raises(ValueError):
        DetectorNormalization(12.0, 0.0)

    values["feature_order"].reverse()
    with pytest.raises(ValueError):
        DetectorNormalization.from_dict(values)
