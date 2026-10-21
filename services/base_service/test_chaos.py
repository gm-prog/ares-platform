import json
import logging
from io import StringIO
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from prometheus_client import REGISTRY

from chaos import ChaosInjector
from main import app
from telemetry import (
    AresJsonFormatter,
    LOG_FORMAT,
    TraceContextFilter,
    configure_json_logging,
)


client = TestClient(app)


def valid_payload(scenario: str, **overrides):
    payload = {
        "time": datetime.now(timezone.utc).isoformat(),
        "targetService": "base_service",
        "scenario": scenario,
    }
    payload.update(overrides)
    return payload


def chaos_counter_value(scenario: str, outcome: str) -> float:
    sample = REGISTRY.get_sample_value(
        "ares_chaos_injections_total",
        {
            "scenario": scenario,
            "target_service": "base_service",
            "outcome": outcome,
        },
    )
    return sample or 0.0


def test_chaos_inject_network_delay(monkeypatch):
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)
    before = chaos_counter_value("network_delay", "success")

    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", latencyMs=25),
    )

    assert response.status_code == 200
    assert response.json() == {
        "status": "injected",
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    assert calls == [25]
    assert chaos_counter_value("network_delay", "success") == before + 1


def test_chaos_inject_pod_failure():
    before = chaos_counter_value("pod_failure", "error")

    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("pod_failure"),
    )

    assert response.status_code == 500
    assert response.json() == {"detail": "Simulated pod failure"}
    assert chaos_counter_value("pod_failure", "error") == before + 1


def test_chaos_inject_invalid_schema_input():
    response = client.post(
        "/api/v1/chaos/inject",
        json={
            "time": datetime.now(timezone.utc).isoformat(),
            "targetService": "base_service",
            "scenario": "unknown_scenario",
        },
    )

    assert response.status_code == 422


def test_resource_log_matches_log_schema():
    stream = StringIO()
    handler = logging.StreamHandler(stream)
    handler.addFilter(TraceContextFilter())
    handler.setFormatter(AresJsonFormatter(LOG_FORMAT))

    root_logger = logging.getLogger()
    previous_handlers = root_logger.handlers[:]
    root_logger.handlers = [handler]

    try:
        response = client.get(
            "/api/v1/resource",
            headers={
                "x-trace-id": "trace-test",
                "x-span-id": "span-test",
            },
        )
    finally:
        root_logger.handlers = previous_handlers
        configure_json_logging()

    assert response.status_code == 200

    output = stream.getvalue().strip().splitlines()
    log_events = [json.loads(line) for line in output]
    log_event = next(
        event
        for event in log_events
        if event["msg"] == "Processing resource request"
    )

    assert set(log_event) == {
        "timestamp",
        "service",
        "level",
        "msg",
        "trace_id",
        "span_id",
    }
    assert log_event["service"] == "ares.base_service"
    assert log_event["level"] == "INFO"
    assert log_event["msg"] == "Processing resource request"
    assert log_event["trace_id"] == "trace-test"
    assert log_event["span_id"] == "span-test"
    datetime.fromisoformat(log_event["timestamp"])


# --- chaos header validation regression ---------------------------------------


def test_chaos_header_valid_json_object_is_validated_and_applied(monkeypatch):
    """A valid JSON object in the header must be validated and injected."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)
    before = chaos_counter_value("network_delay", "success")

    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(valid_payload("network_delay", latencyMs=50)),
        },
    )
    assert response.status_code == 200
    assert calls == [50]
    assert chaos_counter_value("network_delay", "success") == before + 1


def test_chaos_header_malformed_json_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "not valid json"},
    )
    assert response.status_code == 400
    assert "detail" in response.json()


def test_chaos_header_null_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "null"},
    )
    assert response.status_code == 400


def test_chaos_header_list_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "[1, 2, 3]"},
    )
    assert response.status_code == 400


def test_chaos_header_string_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": '"hello"'},
    )
    assert response.status_code == 400


def test_chaos_header_number_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "42"},
    )
    assert response.status_code == 400


def test_chaos_header_boolean_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "true"},
    )
    assert response.status_code == 400


def test_chaos_header_missing_required_field_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": json.dumps({"scenario": "network_delay"})},
    )
    assert response.status_code == 400


def test_chaos_header_unknown_scenario_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("unknown_scenario")
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_unknown_field_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                {**valid_payload("network_delay"), "extraField": True}
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_wrong_type_for_latencyMs_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", latencyMs="not_a_number")
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_latencyMs_below_range_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", latencyMs=-1)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_latencyMs_above_range_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", latencyMs=10001)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_latencyMs_at_max_is_accepted(monkeypatch):
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)

    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", latencyMs=10000)
            ),
        },
    )
    assert response.status_code == 200
    assert calls == [10000]


def test_chaos_header_durationSec_below_range_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("cpu_spike", durationSec=0)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_durationSec_above_range_returns_400():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("cpu_spike", durationSec=6)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_header_durationSec_at_max_is_accepted(monkeypatch):
    calls = []

    async def fake_spike(self, sec):
        calls.append(sec)

    monkeypatch.setattr(ChaosInjector, "inject_cpu_spike", fake_spike)

    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("cpu_spike", durationSec=5)
            ),
        },
    )
    assert response.status_code == 200
    assert calls == [5]


def test_chaos_packetLoss_is_rejected_by_body():
    """packetLoss was removed from the model; supplying it must be rejected."""
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", packetLoss=50),
    )
    assert response.status_code == 422


def test_chaos_packetLoss_is_rejected_by_header():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", packetLoss=50)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_unsupported_target_service_rejected_by_body():
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", targetService="payment_service"),
    )
    assert response.status_code == 400


def test_chaos_unsupported_target_service_rejected_by_header():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("network_delay", targetService="payment_service")
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_latencyMs_ignored_for_pod_failure_rejected_by_body():
    """pod_failure does not accept latencyMs; supplying it must be rejected."""
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("pod_failure", latencyMs=100),
    )
    assert response.status_code == 400


def test_chaos_durationSec_ignored_for_network_delay_rejected_by_body():
    """network_delay does not accept durationSec; supplying it must be rejected."""
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", durationSec=2),
    )
    assert response.status_code == 400


def test_chaos_latencyMs_ignored_for_pod_failure_rejected_by_header():
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                valid_payload("pod_failure", latencyMs=100)
            ),
        },
    )
    assert response.status_code == 400


def test_chaos_invalid_header_does_not_increment_success_counter():
    before = chaos_counter_value("network_delay", "success")
    client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "not json"},
    )
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_invalid_header_does_not_invoke_injector(monkeypatch):
    calls = []

    async def fake_apply(self, payload):
        calls.append(payload)
        return {"status": "injected"}

    monkeypatch.setattr(ChaosInjector, "apply", fake_apply)
    client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": "not json"},
    )
    assert calls == []


def test_chaos_boolean_latencyMs_rejected_by_body():
    """Boolean must not be silently coerced to an integer."""
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", latencyMs=True),
    )
    assert response.status_code == 422


def test_chaos_float_latencyMs_rejected_by_body():
    """Float must not be silently coerced to an integer."""
    response = client.post(
        "/api/v1/chaos/inject",
        json=valid_payload("network_delay", latencyMs=1.5),
    )
    assert response.status_code == 422


# --- chaos timestamp validation -----------------------------------------------


def test_chaos_timestamp_with_utc_z_is_accepted(monkeypatch):
    """A valid RFC 3339 timestamp ending in Z must be accepted."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)

    payload = {
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "network_delay",
        "latencyMs": 100,
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 200
    assert calls == [100]


def test_chaos_timestamp_with_positive_offset_is_accepted(monkeypatch):
    """A valid timestamp with a positive UTC offset must be accepted."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)

    payload = {
        "time": "2026-10-04T12:00:00+05:30",
        "targetService": "base_service",
        "scenario": "network_delay",
        "latencyMs": 200,
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 200
    assert calls == [200]


def test_chaos_timestamp_with_negative_offset_is_accepted(monkeypatch):
    """A valid timestamp with a negative UTC offset must be accepted."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(ms)

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)

    payload = {
        "time": "2026-10-04T12:00:00-07:00",
        "targetService": "base_service",
        "scenario": "network_delay",
        "latencyMs": 300,
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 200
    assert calls == [300]


def test_chaos_timezone_naive_timestamp_is_rejected():
    """A timezone-naive timestamp must be rejected per RFC 3339 contract."""
    payload = {
        "time": "2026-10-04T12:00:00",  # No timezone
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    before = chaos_counter_value("network_delay", "success")
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    # No side effects.
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_invalid_timestamp_is_rejected():
    """An invalid timestamp must be rejected."""
    payload = {
        "time": "not-a-timestamp",
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    before = chaos_counter_value("network_delay", "success")
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_missing_timestamp_is_rejected():
    """A missing required timestamp must be rejected."""
    payload = {
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    before = chaos_counter_value("network_delay", "success")
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_naive_timestamp_via_header_is_rejected():
    """A timezone-naive timestamp in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps(
                {
                    "time": "2026-10-04T12:00:00",  # Naive
                    "targetService": "base_service",
                    "scenario": "network_delay",
                }
            ),
        },
    )
    assert response.status_code == 400
    assert chaos_counter_value("network_delay", "success") == before


# --- chaos timestamp type enforcement -----------------------------------------


def test_chaos_numeric_unix_timestamp_rejected_by_body():
    """A numeric Unix timestamp must be rejected per the RFC 3339 string contract."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": 1696420800,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_numeric_unix_timestamp_rejected_by_header():
    """A numeric Unix timestamp in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": 1696420800,
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_numeric_string_timestamp_rejected_by_body():
    """A numeric string like '1696420800' must be rejected (not a valid RFC 3339 string)."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": "1696420800",
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_numeric_string_timestamp_rejected_by_header():
    """A numeric string in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": "1696420800",
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_float_timestamp_rejected_by_body():
    """A floating-point Unix timestamp must be rejected."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": 1696420800.5,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_null_timestamp_rejected_by_body():
    """A null timestamp must be rejected."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": None,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_boolean_timestamp_rejected_by_body():
    """A boolean timestamp must be rejected."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": True,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


# --- chaos RFC 3339 strict syntax enforcement --------------------------------


def test_chaos_space_separator_rejected_by_body():
    """A space separator instead of T must be rejected per RFC 3339 grammar."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": "2026-10-04 12:00:00+00:00",
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_space_separator_rejected_by_header():
    """A space separator in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": "2026-10-04 12:00:00+00:00",
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_iso_week_date_rejected_by_body():
    """An ISO week-date representation must be rejected per RFC 3339 grammar."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": "2026-W40-7T12:00:00+00:00",
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_iso_week_date_rejected_by_header():
    """An ISO week-date in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": "2026-W40-7T12:00:00+00:00",
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400
    assert chaos_counter_value("network_delay", "success") == before




# --- chaos timezone offset bounds enforcement --------------------------------


@pytest.mark.parametrize(
    "valid_time",
    [
        pytest.param("2026-10-04T12:00:00Z", id="UTC-Z"),
        pytest.param("2026-10-04T12:00:00+05:30", id="positive-offset"),
        pytest.param("2026-10-04T12:00:00-07:00", id="negative-offset"),
        pytest.param("2026-10-04T12:00:00+00:00", id="zero-offset"),
        pytest.param("2026-10-04T12:00:00+23:59", id="max-valid-offset"),
    ],
)
def test_chaos_valid_timezone_offsets_accepted_by_body(monkeypatch, valid_time):
    """Valid timezone offsets must be accepted by the POST body path."""
    async def fake_latency(self, ms):
        pass

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": valid_time,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 200, f"Expected 200 for {valid_time}, got {response.status_code}: {response.text}"
    assert chaos_counter_value("network_delay", "success") == before + 1


@pytest.mark.parametrize(
    "valid_time",
    [
        pytest.param("2026-10-04T12:00:00+05:30", id="positive-offset"),
        pytest.param("2026-10-04T12:00:00-07:00", id="negative-offset"),
    ],
)
def test_chaos_valid_timezone_offsets_accepted_by_header(monkeypatch, valid_time):
    """Valid timezone offsets must be accepted by the header path."""
    async def fake_latency(self, ms):
        pass

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": valid_time,
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 200, f"Expected 200 for {valid_time}, got {response.status_code}: {response.text}"
    assert chaos_counter_value("network_delay", "success") == before + 1


@pytest.mark.parametrize(
    "invalid_time",
    [
        pytest.param("2026-10-04T12:00:00+05:60", id="minute-60"),
        pytest.param("2026-10-04T12:00:00-07:99", id="minute-99"),
        pytest.param("2026-10-04T12:00:00+24:00", id="hour-24"),
        pytest.param("2026-10-04T12:00:00+05", id="missing-minutes"),
    ],
)
def test_chaos_invalid_timezone_offsets_rejected_by_body(invalid_time):
    """Invalid timezone offsets must be rejected by the POST body path (422)."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": invalid_time,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422, f"Expected 422 for {invalid_time}, got {response.status_code}: {response.text}"
    assert chaos_counter_value("network_delay", "success") == before


@pytest.mark.parametrize(
    "invalid_time",
    [
        pytest.param("2026-10-04T12:00:00+05:60", id="minute-60"),
        pytest.param("2026-10-04T12:00:00-07:99", id="minute-99"),
        pytest.param("2026-10-04T12:00:00+24:00", id="hour-24"),
    ],
)
def test_chaos_invalid_timezone_offsets_rejected_by_header(invalid_time):
    """Invalid timezone offsets must be rejected by the header path (400)."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": invalid_time,
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400, f"Expected 400 for {invalid_time}, got {response.status_code}: {response.text}"
    assert chaos_counter_value("network_delay", "success") == before


# --- chaos timestamp whitespace and final-newline regression ----------------


@pytest.mark.parametrize(
    "invalid_time",
    [
        pytest.param("2026-10-04T12:00:00Z\n", id="trailing-newline"),
        pytest.param("2026-10-04T12:00:00Z\r\n", id="trailing-crlf"),
        pytest.param("2026-10-04T12:00:00Z ", id="trailing-space"),
        pytest.param(" 2026-10-04T12:00:00Z", id="leading-space"),
    ],
)
def test_chaos_whitespace_or_newline_timestamp_rejected_by_body(invalid_time):
    """Trailing newlines, CRLF, and leading/trailing spaces must all be rejected."""
    before = chaos_counter_value("network_delay", "success")
    payload = {
        "time": invalid_time,
        "targetService": "base_service",
        "scenario": "network_delay",
    }
    response = client.post("/api/v1/chaos/inject", json=payload)
    assert response.status_code == 422, (
        f"Expected 422 for {invalid_time!r}, got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("network_delay", "success") == before


@pytest.mark.parametrize(
    "invalid_time",
    [
        pytest.param("2026-10-04T12:00:00Z\n", id="trailing-newline"),
        pytest.param("2026-10-04T12:00:00Z\r\n", id="trailing-crlf"),
        pytest.param("2026-10-04T12:00:00Z ", id="trailing-space"),
        pytest.param(" 2026-10-04T12:00:00Z", id="leading-space"),
    ],
)
def test_chaos_whitespace_or_newline_timestamp_rejected_by_header(invalid_time):
    """Whitespace/newline timestamps in the header must also be rejected."""
    before = chaos_counter_value("network_delay", "success")
    response = client.get(
        "/api/v1/resource",
        headers={
            "x-ares-chaos": json.dumps({
                "time": invalid_time,
                "targetService": "base_service",
                "scenario": "network_delay",
            }),
        },
    )
    assert response.status_code == 400, (
        f"Expected 400 for {invalid_time!r}, got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("network_delay", "success") == before


# --- Finding A regression: double-injection prevention ------------------------


def test_chaos_header_plus_body_on_inject_route_rejected():
    """POST /api/v1/chaos/inject with x-ares-chaos header returns 400.

    The body route is the sole input path for this endpoint. Supplying both
    header and body is ambiguous; the middleware rejects the request before
    any injection occurs.
    """
    payload = valid_payload("pod_failure")
    before_success = chaos_counter_value("pod_failure", "success")

    response = client.post(
        "/api/v1/chaos/inject",
        json=payload,
        headers={"x-ares-chaos": json.dumps(payload)},
    )

    assert response.status_code == 400, (
        f"Expected 400 for header+body on inject route, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("pod_failure", "success") == before_success


def test_chaos_header_plus_invalid_body_causes_no_injection():
    """Header + invalid body: zero injections, no counter change.

    When both x-ares-chaos and an invalid body are sent to /api/v1/chaos/inject,
    the middleware must reject before any injection, and the body route must
    never be reached.
    """
    header_payload = valid_payload("pod_failure")
    invalid_body = {"time": "not-a-date", "targetService": "base_service", "scenario": "pod_failure"}
    before_success = chaos_counter_value("pod_failure", "success")

    response = client.post(
        "/api/v1/chaos/inject",
        json=invalid_body,
        headers={"x-ares-chaos": json.dumps(header_payload)},
    )

    assert response.status_code == 400, (
        f"Expected 400 (header rejected on inject route), "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("pod_failure", "success") == before_success


def test_chaos_header_on_non_inject_route_still_works(monkeypatch):
    """x-ares-chaos on /api/v1/resource still triggers header injection."""
    calls = []

    async def fake_apply(self, payload):
        calls.append(payload.scenario)
        return {"triggered": True, "scenario": payload.scenario}

    monkeypatch.setattr(ChaosInjector, "apply", fake_apply)

    payload = valid_payload("pod_failure")
    response = client.get("/api/v1/resource", headers={"x-ares-chaos": json.dumps(payload)})

    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0] == "pod_failure"


def test_chaos_body_without_header_still_works(monkeypatch):
    """POST /api/v1/chaos/inject without header still works normally."""
    calls = []

    async def fake_apply(self, payload):
        calls.append(payload.scenario)
        return {"triggered": True, "scenario": payload.scenario}

    monkeypatch.setattr(ChaosInjector, "apply", fake_apply)

    payload = valid_payload("pod_failure")
    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code == 200
    assert len(calls) == 1


# --- Finding B regression: explicit null for optional numeric fields ----------


def test_chaos_explicit_null_durationSec_rejected_by_body():
    """Explicit null for durationSec is rejected (not treated as omission)."""
    payload = valid_payload("network_delay", durationSec=None)
    before = chaos_counter_value("network_delay", "success")

    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code in (400, 422), (
        f"Expected 400/422 for explicit null durationSec, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_explicit_null_durationSec_rejected_by_header():
    """Explicit null for durationSec via header is rejected."""
    payload = valid_payload("network_delay", durationSec=None)
    before = chaos_counter_value("network_delay", "success")

    response = client.get(
        "/api/v1/resource",
        headers={"x-ares-chaos": json.dumps(payload)},
    )

    assert response.status_code == 400, (
        f"Expected 400 for explicit null durationSec via header, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("network_delay", "success") == before


def test_chaos_explicit_null_latencyMs_rejected_by_body():
    """Explicit null for latencyMs is rejected."""
    payload = valid_payload("cpu_spike", latencyMs=None)
    before = chaos_counter_value("cpu_spike", "success")

    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code in (400, 422), (
        f"Expected 400/422 for explicit null latencyMs, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("cpu_spike", "success") == before


def test_chaos_explicit_null_on_scenario_with_no_params_rejected():
    """Explicit null on pod_failure (accepts neither param) is rejected."""
    payload = valid_payload("pod_failure", latencyMs=None)
    before = chaos_counter_value("pod_failure", "success")

    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code in (400, 422), (
        f"Expected 400/422 for explicit null on parameterless scenario, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("pod_failure", "success") == before


def test_chaos_omitted_optional_params_still_use_defaults(monkeypatch):
    """Omitted optional parameters still work (not confused with explicit null)."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(("latency", ms))

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)

    payload = valid_payload("network_delay")  # latencyMs omitted
    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code == 200
    assert len(calls) == 1
    assert calls[0] == ("latency", 1000)  # default value


def test_chaos_explicit_valid_params_still_accepted(monkeypatch):
    """Explicit valid values for accepted params still work."""
    calls = []

    async def fake_latency(self, ms):
        calls.append(("latency", ms))

    async def fake_cpu(self, sec):
        calls.append(("cpu", sec))

    monkeypatch.setattr(ChaosInjector, "inject_latency", fake_latency)
    monkeypatch.setattr(ChaosInjector, "inject_cpu_spike", fake_cpu)

    payload = valid_payload("combined_chaos", latencyMs=500, durationSec=3)
    response = client.post("/api/v1/chaos/inject", json=payload)

    assert response.status_code == 200
    assert ("latency", 500) in calls
    assert ("cpu", 3) in calls


# --- Blocker A regression: trailing-slash bypass prevention -------------------


def test_chaos_trailing_slash_plus_header_rejected():
    """POST /api/v1/chaos/inject/ (trailing slash) with x-ares-chaos is rejected.

    The middleware's path guard must handle both the canonical and trailing-slash
    forms. Starlette middleware sees the raw path before route normalization, so
    a trailing-slash request could otherwise trigger header injection before the
    router redirects to the canonical route.
    """
    payload = valid_payload("pod_failure")
    before = chaos_counter_value("pod_failure", "success")

    response = client.post(
        "/api/v1/chaos/inject/",
        json=payload,
        headers={"x-ares-chaos": json.dumps(payload)},
    )

    assert response.status_code == 400, (
        f"Expected 400 for header on trailing-slash inject route, "
        f"got {response.status_code}: {response.text}"
    )
    assert chaos_counter_value("pod_failure", "success") == before


def test_chaos_trailing_slash_plus_invalid_body_causes_no_injection(monkeypatch):
    """Trailing-slash + header + invalid body: zero injections."""
    calls = []

    async def fake_apply(self, payload):
        calls.append(payload.scenario)
        return {"triggered": True}

    monkeypatch.setattr(ChaosInjector, "apply", fake_apply)

    header_payload = valid_payload("pod_failure")
    response = client.post(
        "/api/v1/chaos/inject/",
        json={"time": "INVALID"},
        headers={"x-ares-chaos": json.dumps(header_payload)},
    )

    assert response.status_code == 400
    assert len(calls) == 0


# --- Blocker B regression: generated schema excludes null ---------------------


def test_chaos_generated_schema_excludes_null_for_optional_integers():
    """Generated JSON Schema for durationSec/latencyMs describes integer only.

    The runtime rejects explicit null while allowing omission. The generated
    schema must match: ``{"type": "integer"}`` with no ``null`` variant, so
    OpenAPI documentation does not advertise explicit null as valid.

    Additionally, the schema must not contain ``default: null`` because JSON
    Schema guidance recommends that defaults validate against the schema. A
    ``null`` default would mislead clients into sending null, which fails
    runtime validation.
    """
    from models import ChaosPayload

    schema = ChaosPayload.model_json_schema()
    for field_name in ("durationSec", "latencyMs"):
        prop = schema["properties"][field_name]
        # Must not contain anyOf with null, nor type: null
        assert "anyOf" not in prop, (
            f"{field_name} schema should not use anyOf (found: {prop})"
        )
        assert prop.get("type") == "integer", (
            f"{field_name} schema type should be 'integer', got: {prop}"
        )
        # Must not advertise null as default
        assert "default" not in prop or prop["default"] is not None, (
            f"{field_name} schema should not have default: null (found: {prop})"
        )
        # Must not be in required list (field is optional by omission)
        assert field_name not in schema.get("required", []), (
            f"{field_name} should not be required"
        )


def test_chaos_openapi_schema_excludes_null_for_optional_integers():
    """OpenAPI schema for ChaosPayload excludes null for durationSec/latencyMs."""
    openapi = app.openapi()
    chaos_schema = openapi["components"]["schemas"]["ChaosPayload"]
    for field_name in ("durationSec", "latencyMs"):
        prop = chaos_schema["properties"][field_name]
        assert "anyOf" not in prop, (
            f"OpenAPI {field_name} should not use anyOf (found: {prop})"
        )
        assert prop.get("type") == "integer"
        # Must not advertise null as default
        assert "default" not in prop or prop["default"] is not None, (
            f"OpenAPI {field_name} should not have default: null (found: {prop})"
        )
        # Must not be in required list
        assert field_name not in chaos_schema.get("required", []), (
            f"OpenAPI {field_name} should not be required"
        )


def test_chaos_generated_schema_uses_standard_bounds():
    """Generated JSON Schema uses standard minimum/maximum instead of ge/le.

    The standalone chaos_scenario_schema.json contract uses minimum/maximum.
    The generated schema must match to ensure consistency and interoperability
    with standard JSON Schema validators. Pydantic's Field(ge=..., le=...)
    generates non-standard ge/le keys by default, which must be converted.
    """
    from models import ChaosPayload

    schema = ChaosPayload.model_json_schema()

    # durationSec: minimum=1, maximum=5
    duration_prop = schema["properties"]["durationSec"]
    assert duration_prop["type"] == "integer"
    assert duration_prop["minimum"] == 1
    assert duration_prop["maximum"] == 5
    assert "ge" not in duration_prop, "Schema should not contain non-standard 'ge' key"
    assert "le" not in duration_prop, "Schema should not contain non-standard 'le' key"
    assert "default" not in duration_prop or duration_prop["default"] is not None, (
        "Schema should not contain default: null"
    )
    assert "anyOf" not in duration_prop, "Schema should not contain anyOf"

    # latencyMs: minimum=0, maximum=10000
    latency_prop = schema["properties"]["latencyMs"]
    assert latency_prop["type"] == "integer"
    assert latency_prop["minimum"] == 0
    assert latency_prop["maximum"] == 10000
    assert "ge" not in latency_prop, "Schema should not contain non-standard 'ge' key"
    assert "le" not in latency_prop, "Schema should not contain non-standard 'le' key"
    assert "default" not in latency_prop or latency_prop["default"] is not None, (
        "Schema should not contain default: null"
    )
    assert "anyOf" not in latency_prop, "Schema should not contain anyOf"


def test_chaos_openapi_schema_uses_standard_bounds():
    """OpenAPI schema uses standard minimum/maximum instead of ge/le.

    The /openapi.json endpoint must expose the same contract as model_json_schema()
    and the standalone chaos_scenario_schema.json. Standard JSON Schema keywords
    ensure interoperability with OpenAPI tooling and validators.
    """
    openapi = app.openapi()
    chaos_schema = openapi["components"]["schemas"]["ChaosPayload"]

    # durationSec: minimum=1, maximum=5
    duration_prop = chaos_schema["properties"]["durationSec"]
    assert duration_prop["type"] == "integer"
    # OpenAPI may represent as float (1.0) or int (1); both are valid
    assert duration_prop["minimum"] == 1 or duration_prop["minimum"] == 1.0
    assert duration_prop["maximum"] == 5 or duration_prop["maximum"] == 5.0
    assert "ge" not in duration_prop, "OpenAPI should not contain non-standard 'ge' key"
    assert "le" not in duration_prop, "OpenAPI should not contain non-standard 'le' key"
    assert "default" not in duration_prop or duration_prop["default"] is not None, (
        "OpenAPI should not contain default: null"
    )
    assert "anyOf" not in duration_prop, "OpenAPI should not contain anyOf"

    # latencyMs: minimum=0, maximum=10000
    latency_prop = chaos_schema["properties"]["latencyMs"]
    assert latency_prop["type"] == "integer"
    assert latency_prop["minimum"] == 0 or latency_prop["minimum"] == 0.0
    assert latency_prop["maximum"] == 10000 or latency_prop["maximum"] == 10000.0
    assert "ge" not in latency_prop, "OpenAPI should not contain non-standard 'ge' key"
    assert "le" not in latency_prop, "OpenAPI should not contain non-standard 'le' key"
    assert "default" not in latency_prop or latency_prop["default"] is not None, (
        "OpenAPI should not contain default: null"
    )
    assert "anyOf" not in latency_prop, "OpenAPI should not contain anyOf"


def test_chaos_explicit_null_still_rejected_at_runtime():
    """Explicit null for durationSec is rejected (runtime + schema consistency)."""
    from pydantic import ValidationError
    from models import ChaosPayload

    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({
            "time": "2026-10-04T12:00:00Z",
            "targetService": "base_service",
            "scenario": "network_delay",
            "durationSec": None,
        })


def test_chaos_omitted_field_still_defaults_to_none():
    """Omitted durationSec/latencyMs still default to None (not broken by schema fix)."""
    from models import ChaosPayload

    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "pod_failure",
    })
    assert payload.durationSec is None
    assert payload.latencyMs is None


def test_chaos_valid_integer_still_accepted():
    """Valid integer values for optional fields still work after schema fix."""
    from models import ChaosPayload

    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "combined_chaos",
        "latencyMs": 500,
        "durationSec": 3,
    })
    assert payload.latencyMs == 500
    assert payload.durationSec == 3


def test_chaos_durationSec_boundary_values():
    """durationSec accepts boundary values and rejects out-of-range."""
    from pydantic import ValidationError
    from models import ChaosPayload

    # Lower boundary (1) accepted
    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "cpu_spike",
        "durationSec": 1,
    })
    assert payload.durationSec == 1

    # Upper boundary (5) accepted
    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "cpu_spike",
        "durationSec": 5,
    })
    assert payload.durationSec == 5

    # Below lower boundary (0) rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({
            "time": "2026-10-04T12:00:00Z",
            "targetService": "base_service",
            "scenario": "cpu_spike",
            "durationSec": 0,
        })

    # Above upper boundary (6) rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({
            "time": "2026-10-04T12:00:00Z",
            "targetService": "base_service",
            "scenario": "cpu_spike",
            "durationSec": 6,
        })


def test_chaos_latencyMs_boundary_values():
    """latencyMs accepts boundary values and rejects out-of-range."""
    from pydantic import ValidationError
    from models import ChaosPayload

    # Lower boundary (0) accepted
    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "network_delay",
        "latencyMs": 0,
    })
    assert payload.latencyMs == 0

    # Upper boundary (10000) accepted
    payload = ChaosPayload.model_validate({
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "network_delay",
        "latencyMs": 10000,
    })
    assert payload.latencyMs == 10000

    # Below lower boundary (-1) rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({
            "time": "2026-10-04T12:00:00Z",
            "targetService": "base_service",
            "scenario": "network_delay",
            "latencyMs": -1,
        })

    # Above upper boundary (10001) rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({
            "time": "2026-10-04T12:00:00Z",
            "targetService": "base_service",
            "scenario": "network_delay",
            "latencyMs": 10001,
        })


def test_chaos_optional_integers_reject_type_coercion():
    """Optional integer fields reject float, string, and boolean coercion."""
    from pydantic import ValidationError
    from models import ChaosPayload

    base = {
        "time": "2026-10-04T12:00:00Z",
        "targetService": "base_service",
        "scenario": "cpu_spike",
    }

    # Float rejected (strict integer validation)
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base, "durationSec": 3.5})

    # String rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base, "durationSec": "3"})

    # Boolean rejected
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base, "durationSec": True})

    # Same for latencyMs
    base_latency = {**base, "scenario": "network_delay"}
    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base_latency, "latencyMs": 500.5})

    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base_latency, "latencyMs": "500"})

    with pytest.raises(ValidationError):
        ChaosPayload.model_validate({**base_latency, "latencyMs": False})
