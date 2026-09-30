import json

import pytest

from scripts.payment_telemetry import (
    TelemetryObservation,
    append_observation,
    collect_observation,
    evaluate_detector,
    load_observations,
    replay_observations,
)


def make_observation(**overrides):
    values = {
        "timestamp": "2026-09-30T12:00:00+00:00",
        "service": "payment_service",
        "window_seconds": 2.0,
        "request_count": 2,
        "error_count": 1,
        "error_rate_pct": 50.0,
        "avg_latency_ms": 24.0,
        "cpu_usage_pct": 17.5,
        "packet_loss_pct": None,
        "fault_latency_ms": 0.0,
        "fault_error_rate_pct": 0.0,
        "detector_evaluated": False,
        "detector_result": None,
        "detector_skip_reason": "Detector evaluation pending",
    }
    values.update(overrides)
    return TelemetryObservation(**values)


class FakeResponse:
    def __init__(self, status_code=200, body=None):
        self.status_code = status_code
        self.body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self.body


class FakeRequester:
    def __init__(self, payment_statuses=(200, 500), detector_body=None):
        self.payment_statuses = iter(payment_statuses)
        self.detector_body = detector_body or {"is_anomaly": False}
        self.calls = []

    def get(self, url, **kwargs):
        self.calls.append(("GET", url, kwargs))
        return FakeResponse(body={"inject_latency_ms": 125.0, "error_rate_pct": 25.0})

    def post(self, url, **kwargs):
        self.calls.append(("POST", url, kwargs))
        if url.endswith("/api/v1/pay"):
            return FakeResponse(status_code=next(self.payment_statuses))
        return FakeResponse(body=self.detector_body)


def test_observation_serialization_is_json_serializable():
    observation = make_observation()

    restored = TelemetryObservation.model_validate_json(observation.model_dump_json())

    assert restored == observation
    assert json.loads(observation.model_dump_json())["packet_loss_pct"] is None


def test_experiment_phase_validation_and_legacy_jsonl_compatibility(tmp_path):
    with pytest.raises(ValueError):
        make_observation(experiment_phase="baseline")

    legacy = make_observation().model_dump(mode="json")
    legacy.pop("experiment_phase")
    legacy.pop("avg_success_latency_ms")
    legacy.pop("avg_error_latency_ms")
    path = tmp_path / "legacy.jsonl"
    path.write_text(json.dumps(legacy) + "\n", encoding="utf-8")

    loaded, errors = load_observations(path)

    assert not errors
    assert loaded[0].experiment_phase is None
    assert loaded[0].avg_success_latency_ms is None


def test_jsonl_has_one_observation_per_line(tmp_path):
    path = tmp_path / "run.jsonl"
    append_observation(path, make_observation())
    append_observation(path, make_observation(request_count=3))

    lines = path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    assert all(isinstance(json.loads(line), dict) for line in lines)


def test_collection_aggregates_real_request_results(monkeypatch):
    requester = FakeRequester()
    clocks = iter([0.0, 0.010, 0.020, 0.030, 0.050, 0.060])
    monkeypatch.setattr("scripts.payment_telemetry.time.perf_counter", lambda: next(clocks))
    monkeypatch.setattr("scripts.payment_telemetry.time.sleep", lambda _seconds: None)
    cpu_samples = iter([0.0, 12.5])

    observation = collect_observation(
        experiment_phase="normal",
        request_count=2,
        request_interval_seconds=0.1,
        requester=requester,
        cpu_reader=lambda: next(cpu_samples),
    )

    assert observation.request_count == 2
    assert observation.error_count == 1
    assert observation.error_rate_pct == 50.0
    assert observation.avg_latency_ms == pytest.approx(15.0)
    assert observation.window_seconds == 0.06
    assert observation.fault_latency_ms == 125.0
    assert observation.fault_error_rate_pct == 25.0
    assert observation.cpu_usage_pct == 12.5
    assert observation.avg_success_latency_ms == pytest.approx(10.0)
    assert observation.avg_error_latency_ms == pytest.approx(20.0)


def test_unavailable_packet_loss_remains_null_and_is_not_a_detector_input():
    requester = FakeRequester(payment_statuses=(200,))

    observation = collect_observation(
        experiment_phase="normal",
        request_count=1,
        request_interval_seconds=0,
        requester=requester,
        cpu_reader=lambda: 10.0,
    )

    assert observation.packet_loss_pct is None
    assert observation.detector_evaluated is True
    detector_calls = [call for call in requester.calls if call[1].endswith("/api/v1/detect")]
    assert len(detector_calls) == 1
    assert detector_calls[0][2]["json"] == {
        "avg_latency_ms": observation.avg_latency_ms,
        "error_rate_pct": observation.error_rate_pct,
    }


def test_payment_http_failure_is_not_reported_as_packet_loss():
    requester = FakeRequester(payment_statuses=(500,))

    observation = collect_observation(
        experiment_phase="degraded",
        request_count=1,
        request_interval_seconds=0,
        requester=requester,
        cpu_reader=lambda: 10.0,
    )

    assert observation.error_count == 1
    assert observation.error_rate_pct == 100.0
    assert observation.packet_loss_pct is None
    assert observation.detector_evaluated is True


def test_packet_loss_is_preserved_but_excluded_from_detector_payload():
    requester = FakeRequester(detector_body={"is_anomaly": True, "root_cause": "avg_latency_ms"})
    observation = make_observation(packet_loss_pct=0.25)

    result = evaluate_detector(observation, requester=requester)

    detector_calls = [call for call in requester.calls if call[1].endswith("/api/v1/detect")]
    assert len(detector_calls) == 1
    assert detector_calls[0][2]["json"] == {
        "avg_latency_ms": 24.0,
        "error_rate_pct": 50.0,
    }
    assert result.detector_evaluated is True
    assert result.detector_result["is_anomaly"] is True
    assert result.packet_loss_pct == 0.25
    assert result.cpu_usage_pct == 17.5


def test_recorded_raw_telemetry_remains_compatible_and_replayable(tmp_path):
    path = tmp_path / "replay.jsonl"
    complete = make_observation(
        packet_loss_pct=0.25,
        detector_evaluated=True,
        detector_result={"is_anomaly": False},
        detector_skip_reason=None,
    )
    append_observation(path, make_observation())
    append_observation(path, complete)
    loaded, errors = load_observations(path)
    requester = FakeRequester()

    replayed, replay_errors = replay_observations(
        loaded, evaluate=True, requester=requester
    )

    assert not errors
    assert replayed == 2
    assert not replay_errors
    assert loaded[0].packet_loss_pct is None
    assert loaded[1].packet_loss_pct == 0.25
    assert loaded[1].cpu_usage_pct == 17.5
    assert loaded[1].avg_success_latency_ms is None
    assert sum(url.endswith("/api/v1/detect") for _, url, _ in requester.calls) == 2
    assert all(
        set(kwargs["json"]) == {"avg_latency_ms", "error_rate_pct"}
        for _, url, kwargs in requester.calls
        if url.endswith("/api/v1/detect")
    )


def test_malformed_jsonl_rows_are_skipped_safely(tmp_path):
    path = tmp_path / "mixed.jsonl"
    path.write_text(
        make_observation().model_dump_json() + "\nnot-json\n{\"service\": \"payment_service\"}\n",
        encoding="utf-8",
    )

    loaded, errors = load_observations(path)

    assert len(loaded) == 1
    assert len(errors) == 2
    assert errors[0].startswith("line 2:")
    assert errors[1].startswith("line 3:")
