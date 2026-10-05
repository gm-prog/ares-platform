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


# --- Phase 0.24: operational ingestion -----------------------------------------


def test_operational_payload_contains_only_operational_fields():
    from scripts.payment_telemetry import (
        NON_OPERATIONAL_LOCAL_FIELDS,
        operational_payload,
    )

    payload = operational_payload(
        make_observation(avg_success_latency_ms=10.0, avg_error_latency_ms=20.0),
        source_run="run-abc",
    )

    assert set(payload) == {
        "observation_id",
        "observed_at",
        "service_name",
        "window_seconds",
        "request_count",
        "error_count",
        "error_rate_pct",
        "avg_latency_ms",
        "avg_success_latency_ms",
        "avg_error_latency_ms",
        "source_run",
    }
    assert payload["observed_at"] == "2026-09-30T12:00:00+00:00"
    assert payload["service_name"] == "payment_service"
    assert payload["avg_latency_ms"] == 24.0
    assert payload["avg_success_latency_ms"] == 10.0
    assert payload["avg_error_latency_ms"] == 20.0
    assert not set(payload) & set(NON_OPERATIONAL_LOCAL_FIELDS)
    for experimental in (
        "experiment_phase",
        "fault_latency_ms",
        "fault_error_rate_pct",
        "cpu_usage_pct",
        "packet_loss_pct",
        "detector_evaluated",
        "detector_result",
        "detector_skip_reason",
    ):
        assert experimental in NON_OPERATIONAL_LOCAL_FIELDS
        assert experimental not in payload


def test_operational_payload_omits_unknown_optionals():
    from scripts.payment_telemetry import operational_payload

    payload = operational_payload(
        make_observation(cpu_usage_pct=None, packet_loss_pct=None)
    )

    assert "source_run" not in payload
    assert "avg_success_latency_ms" not in payload
    assert "avg_error_latency_ms" not in payload


def test_operational_observation_id_is_stable_and_path_free():
    from scripts.payment_telemetry import operational_observation_id

    first = operational_observation_id(make_observation())
    second = operational_observation_id(make_observation())
    different = operational_observation_id(make_observation(request_count=3))

    assert first == second
    assert first != different
    assert "payment_service" in first
    assert "/" not in first
    assert "\\" not in first


def test_operational_projection_fails_closed_if_an_experimental_field_leaks(monkeypatch):
    from scripts import payment_telemetry

    monkeypatch.setattr(payment_telemetry, "NON_OPERATIONAL_LOCAL_FIELDS", ("service_name",))
    with pytest.raises(ValueError) as error:
        payment_telemetry.operational_payload(make_observation())

    assert "service_name" in str(error.value)


class RecordingRequester:
    """Requester that records calls and returns or raises a configured result."""

    def __init__(self, status_code=201, raises=None):
        self.status_code = status_code
        self.raises = raises
        self.calls = []

    def post(self, url, **kwargs):
        self.calls.append((url, kwargs))
        if self.raises is not None:
            raise self.raises
        response = FakeResponse(status_code=self.status_code)
        return response


def test_publish_observation_makes_one_bounded_request():
    from scripts.payment_telemetry import publish_observation

    requester = RecordingRequester(status_code=201)
    outcome = publish_observation(
        make_observation(avg_success_latency_ms=10.0, avg_error_latency_ms=20.0),
        incident_service_url="http://127.0.0.1:8003/",
        source_run="run-1",
        requester=requester,
        timeout_seconds=2.5,
    )

    assert outcome.attempted is True
    assert outcome.ok is True
    assert outcome.status_code == 201
    assert len(requester.calls) == 1
    url, kwargs = requester.calls[0]
    assert url == "http://127.0.0.1:8003/api/v1/telemetry/observations"
    assert kwargs["timeout"] == 2.5
    assert kwargs["json"]["source_run"] == "run-1"
    assert set(kwargs["json"]) == {
        "observation_id",
        "observed_at",
        "service_name",
        "window_seconds",
        "request_count",
        "error_count",
        "error_rate_pct",
        "avg_latency_ms",
        "avg_success_latency_ms",
        "avg_error_latency_ms",
        "source_run",
    }


def test_publish_failure_is_reported_without_retry_or_exception():
    import requests as requests_module

    from scripts.payment_telemetry import publish_observation

    requester = RecordingRequester(
        raises=requests_module.exceptions.ConnectionError("connection refused")
    )
    outcome = publish_observation(
        make_observation(),
        incident_service_url="http://127.0.0.1:8003",
        requester=requester,
    )

    assert outcome.attempted is True
    assert outcome.ok is False
    assert outcome.status_code is None
    assert "connection refused" in outcome.detail
    assert len(requester.calls) == 1  # no retry, no loop
    assert "ingestion failed" in outcome.describe("obs")


def run_collector(monkeypatch, argv, tmp_path, observation=None):
    from scripts import collect_telemetry

    observations = observation if observation is not None else [make_observation()]
    monkeypatch.setattr(
        collect_telemetry, "collect_observation", lambda **kwargs: observations.pop(0)
    )
    monkeypatch.setattr("sys.argv", ["collect_telemetry.py", *argv])
    return collect_telemetry.main()


def test_collection_without_the_flag_never_publishes(monkeypatch, tmp_path):
    from scripts import collect_telemetry

    def forbidden(**kwargs):  # pragma: no cover - must never be reached
        raise AssertionError("ingestion must not run without --incident-service-url")

    monkeypatch.setattr(collect_telemetry, "publish_observation", forbidden)
    output = tmp_path / "run.jsonl"

    exit_code = run_collector(
        monkeypatch,
        ["--phase", "normal", "--output", str(output), "--requests", "2"],
        tmp_path,
    )

    assert exit_code == 0
    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert TelemetryObservation.model_validate_json(lines[0]).request_count == 2


def test_collection_with_the_flag_publishes_and_keeps_the_local_record(
    monkeypatch, tmp_path, capsys
):
    from scripts import collect_telemetry
    from scripts.payment_telemetry import IngestionOutcome

    calls = []

    def fake_publish(observation, **kwargs):
        calls.append((observation, kwargs))
        return IngestionOutcome(attempted=True, ok=True, status_code=201)

    monkeypatch.setattr(collect_telemetry, "publish_observation", fake_publish)
    output = tmp_path / "run-2026-10-05.jsonl"
    output.write_text('{"sentinel": "keep me"}\n', encoding="utf-8")
    observation = make_observation()

    exit_code = run_collector(
        monkeypatch,
        [
            "--phase",
            "normal",
            "--output",
            str(output),
            "--incident-service-url",
            "http://127.0.0.1:8003",
        ],
        tmp_path,
        observation=[observation],
    )

    assert exit_code == 0
    assert len(calls) == 1
    published, kwargs = calls[0]
    assert published is observation
    assert kwargs["incident_service_url"] == "http://127.0.0.1:8003"
    assert kwargs["source_run"] == "run-2026-10-05"
    assert kwargs["timeout_seconds"] == 5.0
    lines = output.read_text(encoding="utf-8").splitlines()
    assert lines[0] == '{"sentinel": "keep me"}'
    assert len(lines) == 2
    assert TelemetryObservation.model_validate_json(lines[1]) == observation
    assert "ingested into the incident service" in capsys.readouterr().out


def test_failed_ingestion_exits_non_zero_and_leaves_the_jsonl_unchanged(
    monkeypatch, tmp_path, capsys
):
    from scripts import collect_telemetry
    from scripts.payment_telemetry import IngestionOutcome

    monkeypatch.setattr(
        collect_telemetry,
        "publish_observation",
        lambda observation, **kwargs: IngestionOutcome(
            attempted=True, ok=False, detail="ConnectionError: refused"
        ),
    )
    output = tmp_path / "run.jsonl"
    observation = make_observation()

    exit_code = run_collector(
        monkeypatch,
        [
            "--phase",
            "normal",
            "--output",
            str(output),
            "--incident-service-url",
            "http://127.0.0.1:8003",
        ],
        tmp_path,
        observation=[observation],
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "ingestion failed" in captured.out.lower()
    assert "local observation" in captured.err
    lines = output.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert TelemetryObservation.model_validate_json(lines[0]) == observation


def test_partial_ingestion_failure_still_exits_non_zero(monkeypatch, tmp_path, capsys):
    from scripts import collect_telemetry
    from scripts.payment_telemetry import IngestionOutcome

    outcomes = iter(
        [
            IngestionOutcome(attempted=True, ok=True, status_code=201),
            IngestionOutcome(attempted=True, ok=False, detail="Timeout: slow"),
        ]
    )
    monkeypatch.setattr(
        collect_telemetry,
        "publish_observation",
        lambda observation, **kwargs: next(outcomes),
    )
    output = tmp_path / "run.jsonl"

    exit_code = run_collector(
        monkeypatch,
        [
            "--phase",
            "normal",
            "--windows",
            "2",
            "--output",
            str(output),
            "--incident-service-url",
            "http://127.0.0.1:8003",
        ],
        tmp_path,
        observation=[make_observation(), make_observation(request_count=3)],
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert "1 of 2" in captured.err
    assert len(output.read_text(encoding="utf-8").splitlines()) == 2


@pytest.mark.parametrize("timeout", ["0", "-1"])
def test_ingestion_timeout_must_be_positive(monkeypatch, timeout):
    monkeypatch.setattr(
        "sys.argv",
        [
            "collect_telemetry.py",
            "--phase",
            "normal",
            "--incident-service-url",
            "http://127.0.0.1:8003",
            "--ingest-timeout",
            timeout,
        ],
    )

    from scripts import collect_telemetry

    with pytest.raises(SystemExit) as error:
        collect_telemetry.main()

    assert error.value.code == 2
