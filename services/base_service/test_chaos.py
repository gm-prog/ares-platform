import json
import logging
from io import StringIO
from datetime import datetime, timezone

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
