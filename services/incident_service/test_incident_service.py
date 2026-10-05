"""Tests for the Phase 0.24 operational telemetry and incident state service.

Every test runs against a temporary SQLite database; the real
``data/runtime/ares.db`` is never opened. API tests override the store
dependency so the application lifespan (which would build the default store)
never runs.

The suite asserts behaviour, not just status codes: refusals must leave state
untouched, ingestion must stay idempotent, history must stay append-only, and
writes must be atomic even when the second write of a transaction fails.
"""

from __future__ import annotations

import ast
from contextlib import contextmanager
import json
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.incident_service import main as incident_main
from services.incident_service.main import app, get_store
from services.incident_service.schemas import ALLOWED_TRANSITIONS
from services.incident_service.store import (
    DEFAULT_DB_ENV,
    IncidentStore,
    StoreError,
    default_db_path,
)

SERVICE_MODULE_DIR = Path(incident_main.__file__).parent
SERVICE_SOURCE = sorted(
    path for path in SERVICE_MODULE_DIR.glob("*.py") if path.name != Path(__file__).name
)

OBSERVED_AT = "2026-10-05T10:00:00+00:00"
FIRED_AT = "2026-10-05T10:00:05+00:00"


# --- helpers -------------------------------------------------------------------


def observation_payload(**overrides):
    payload = {
        "observation_id": "obs-0001",
        "observed_at": OBSERVED_AT,
        "service_name": "payment_service",
        "window_seconds": 2.0,
        "request_count": 20,
        "error_count": 3,
        "error_rate_pct": 15.0,
        "avg_latency_ms": 42.5,
        "avg_success_latency_ms": 30.0,
        "avg_error_latency_ms": 120.0,
        "source_run": "run-2026-10-05T10-00-00-000000",
    }
    payload.update(overrides)
    return payload


def alert_payload(**overrides):
    payload = {
        "alert_id": "alert-0001",
        "status": "firing",
        "service_name": "payment_service",
        "severity": "high",
        "condition": "error_rate_pct > 5",
        "summary": "Elevated error rate observed by the payment monitor",
        "fired_at": FIRED_AT,
        "observation_id": "obs-0001",
        "labels": {"team": "payments", "environment": "local"},
    }
    payload.update(overrides)
    return payload


def store_alert(**overrides):
    """Alert mapping for direct store calls (store takes mappings, not models)."""
    payload = alert_payload(**overrides)
    payload["fired_at"] = datetime.fromisoformat(payload["fired_at"])
    return payload


def store_observation(**overrides):
    payload = observation_payload(**overrides)
    payload["observed_at"] = datetime.fromisoformat(payload["observed_at"])
    return payload


def parse_api_timestamp(text: str) -> datetime:
    """Parse a response timestamp; Pydantic serialises UTC as RFC 3339 ``Z``.

    ``datetime.fromisoformat`` only accepts the ``Z`` suffix from Python 3.11,
    so normalise it first, matching the existing scripts convention.
    """
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def moment(seconds: int) -> datetime:
    return datetime(2026, 10, 5, 10, 0, seconds, tzinfo=timezone.utc)


def seed_observation(store: IncidentStore, **overrides) -> None:
    """Store the observation that store-level alerts reference."""
    _, created = store.insert_observation(store_observation(**overrides))
    assert created is True


@pytest.fixture()
def store(tmp_path) -> IncidentStore:
    created = IncidentStore(tmp_path / "ares-test.db")
    created.initialize()
    assert created.db_path.name == "ares-test.db"
    return created


@pytest.fixture()
def client(store):
    app.dependency_overrides[get_store] = lambda: store
    test_client = TestClient(app)
    try:
        yield test_client
    finally:
        test_client.close()
        app.dependency_overrides.clear()


def start_incident(client, **overrides) -> dict:
    """Store an observation and open one incident through the alert API."""
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    response = client.post("/api/v1/alerts", json=alert_payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def counters_snapshot(client) -> dict:
    return client.get("/metrics").json()["counters"]


# --- health --------------------------------------------------------------------


def test_health_reports_running_service_and_reachable_store(client):
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.json() == {
        "status": "healthy",
        "service": "incident-manager",
        "database": "ok",
    }
    assert "/" not in json.dumps(response.json())  # no filesystem paths


class UnusableStore:
    """Minimal stand-in that reports an unreachable database."""

    def usable(self) -> bool:
        return False


def test_health_reports_503_when_store_is_unusable():
    app.dependency_overrides[get_store] = lambda: UnusableStore()
    try:
        client = TestClient(app)
        response = client.get("/healthz")
        client.close()
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 503
    assert response.json() == {
        "status": "unhealthy",
        "service": "incident-manager",
        "database": "unavailable",
    }


def test_default_store_path_is_the_ignored_local_runtime_database(monkeypatch):
    monkeypatch.delenv(DEFAULT_DB_ENV, raising=False)
    path = default_db_path()

    assert path.parts[-3:] == ("data", "runtime", "ares.db")
    gitignore = Path(__file__).resolve().parents[2] / ".gitignore"
    assert "/data/runtime/" in gitignore.read_text(encoding="utf-8")

    monkeypatch.setenv(DEFAULT_DB_ENV, "/tmp/other.db")
    assert str(default_db_path()) == "/tmp/other.db"


def test_incident_service_imports_only_allowed_modules():
    """No HTTP client, detector import, broker, subprocess, or ML framework."""
    allowed = {
        "__future__",
        "collections",
        "contextlib",
        "datetime",
        "json",
        "logging",
        "os",
        "pathlib",
        "sqlite3",
        "typing",
        "uuid",
        "fastapi",
        "pydantic",
        "services",
    }
    imported: set[str] = set()
    for path in SERVICE_SOURCE:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])

    assert imported <= allowed, sorted(imported - allowed)


# --- telemetry ingestion -------------------------------------------------------


def test_observation_round_trip_stores_normalized_operational_fields(client):
    created = client.post("/api/v1/telemetry/observations", json=observation_payload())
    assert created.status_code == 201
    assert created.json()["status"] == "created"

    fetched = client.get("/api/v1/telemetry/observations/obs-0001")
    assert fetched.status_code == 200
    body = fetched.json()

    assert body["observation_id"] == "obs-0001"
    assert body["service_name"] == "payment_service"
    assert body["window_seconds"] == 2.0
    assert body["request_count"] == 20
    assert body["error_count"] == 3
    assert body["error_rate_pct"] == 15.0
    assert body["avg_latency_ms"] == 42.5
    assert body["avg_success_latency_ms"] == 30.0
    assert body["avg_error_latency_ms"] == 120.0
    assert body["source_run"] == "run-2026-10-05T10-00-00-000000"
    assert set(body) == {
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
        "received_at",
    }


def test_optional_measurements_may_be_absent(client):
    payload = observation_payload()
    for optional in ("avg_success_latency_ms", "avg_error_latency_ms", "source_run"):
        payload.pop(optional)

    assert client.post("/api/v1/telemetry/observations", json=payload).status_code == 201
    body = client.get("/api/v1/telemetry/observations/obs-0001").json()
    assert body["avg_success_latency_ms"] is None
    assert body["avg_error_latency_ms"] is None
    assert body["source_run"] is None


@pytest.mark.parametrize(
    "field",
    [
        "experiment_phase",
        "fault_latency_ms",
        "fault_error_rate_pct",
        "cpu_usage_pct",
        "packet_loss_pct",
        "detector_evaluated",
        "detector_result",
        "detector_skip_reason",
    ],
)
def test_experimental_evidence_fields_are_never_stored(client, field):
    payload = observation_payload(**{field: 1.0})
    response = client.post("/api/v1/telemetry/observations", json=payload)

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "extra_forbidden"
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 0


@pytest.mark.parametrize(
    "field",
    [
        "observation_id",
        "observed_at",
        "service_name",
        "window_seconds",
        "request_count",
        "error_count",
        "error_rate_pct",
        "avg_latency_ms",
    ],
)
def test_missing_required_measurements_are_rejected(client, field):
    payload = observation_payload()
    payload.pop(field)
    response = client.post("/api/v1/telemetry/observations", json=payload)

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "missing"
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("window_seconds", 0),
        ("window_seconds", -1.5),
        ("request_count", 0),
        ("error_count", -1),
        ("error_count", 21),
        ("error_rate_pct", 100.5),
        ("error_rate_pct", -0.1),
        ("avg_latency_ms", -0.1),
        ("avg_success_latency_ms", -1.0),
        ("avg_error_latency_ms", -1.0),
    ],
)
def test_out_of_range_measurements_are_rejected(client, field, value):
    response = client.post(
        "/api/v1/telemetry/observations", json=observation_payload(**{field: value})
    )

    assert response.status_code == 400
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 0


def test_error_count_above_request_count_is_rejected(client):
    response = client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(error_count=20, request_count=19),
    )

    assert response.status_code == 400
    assert "error_count cannot exceed request_count" in json.dumps(response.json())


@pytest.mark.parametrize("value", ["41.5", True, [41.5], {"value": 41.5}])
def test_values_are_never_silently_coerced(client, value):
    response = client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(avg_latency_ms=value),
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "float_type"


@pytest.mark.parametrize("literal", ["NaN", "Infinity", "-Infinity"])
def test_non_finite_measurements_are_rejected(client, literal):
    body = json.dumps(observation_payload()).replace("42.5", literal)
    response = client.post(
        "/api/v1/telemetry/observations",
        content=body,
        headers={"content-type": "application/json"},
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "finite_number"
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 0


def test_nan_string_is_not_treated_as_a_measurement(client):
    response = client.post(
        "/api/v1/telemetry/observations", json=observation_payload(avg_latency_ms="NaN")
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "float_type"


def test_timezone_naive_observed_at_is_rejected(client):
    response = client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(observed_at="2026-10-05T10:00:00"),
    )

    assert response.status_code == 400
    assert "timezone" in json.dumps(response.json())


def test_offset_timestamp_is_stored_as_the_same_instant(client):
    response = client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(observed_at="2026-10-05T15:30:00+05:30"),
    )

    assert response.status_code == 201
    stored = client.get("/api/v1/telemetry/observations/obs-0001").json()
    assert parse_api_timestamp(stored["observed_at"]) == datetime(
        2026, 10, 5, 10, 0, tzinfo=timezone.utc
    )
    assert stored["observed_at"].endswith(("Z", "+00:00"))
    assert stored["received_at"].endswith(("Z", "+00:00"))


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("observation_id", ""),
        ("observation_id", "   "),
        ("service_name", ""),
        ("service_name", "  "),
        ("source_run", ""),
    ],
)
def test_blank_identifiers_are_rejected(client, field, value):
    assert (
        client.post(
            "/api/v1/telemetry/observations", json=observation_payload(**{field: value})
        ).status_code
        == 400
    )


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("observation_id", "x" * 500),
        ("service_name", "x" * 500),
        ("source_run", "x" * 500),
    ],
)
def test_oversized_identifiers_are_rejected(client, field, value):
    assert (
        client.post(
            "/api/v1/telemetry/observations", json=observation_payload(**{field: value})
        ).status_code
        == 400
    )


def test_redelivered_observation_is_an_explicit_no_op(client, store):
    first = client.post("/api/v1/telemetry/observations", json=observation_payload())
    second = client.post("/api/v1/telemetry/observations", json=observation_payload())

    assert first.status_code == 201
    assert second.status_code == 200
    assert second.json()["status"] == "already_recorded"
    assert second.json()["observation"] == first.json()["observation"]
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 1
    assert second.json()["observation"]["received_at"] == first.json()["observation"]["received_at"]
    assert store.usable()


def test_conflicting_reuse_of_an_observation_id_is_rejected_without_mutation(client):
    original = client.post(
        "/api/v1/telemetry/observations", json=observation_payload()
    ).json()["observation"]

    conflict = client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(avg_latency_ms=99.0),
    )

    assert conflict.status_code == 409
    assert conflict.json()["observation_id"] == "obs-0001"
    stored = client.get("/api/v1/telemetry/observations/obs-0001").json()
    assert stored == original
    assert client.get("/api/v1/telemetry/observations").json()["count"] == 1


def test_unknown_observation_is_404(client):
    response = client.get("/api/v1/telemetry/observations/missing")

    assert response.status_code == 404
    assert response.json()["observation_id"] == "missing"
    assert "data/runtime" not in json.dumps(response.json())


def test_listing_is_newest_first_filterable_and_bounded(client):
    older = observation_payload(
        observation_id="obs-older", observed_at="2026-10-05T09:00:00+00:00"
    )
    newer = observation_payload(
        observation_id="obs-newer",
        observed_at="2026-10-05T11:00:00+00:00",
        service_name="checkout_service",
    )
    assert client.post("/api/v1/telemetry/observations", json=older).status_code == 201
    assert client.post("/api/v1/telemetry/observations", json=newer).status_code == 201

    everything = client.get("/api/v1/telemetry/observations")
    assert everything.status_code == 200
    assert [item["observation_id"] for item in everything.json()["observations"]] == [
        "obs-newer",
        "obs-older",
    ]
    assert everything.json()["count"] == 2
    assert everything.json()["limit"] == 50

    filtered = client.get(
        "/api/v1/telemetry/observations", params={"service_name": "checkout_service"}
    )
    assert [item["observation_id"] for item in filtered.json()["observations"]] == [
        "obs-newer"
    ]

    bounded = client.get("/api/v1/telemetry/observations", params={"limit": 1})
    assert bounded.json()["count"] == 1
    assert bounded.json()["limit"] == 1

    since = client.get(
        "/api/v1/telemetry/observations", params={"since": "2026-10-05T10:30:00+00:00"}
    )
    assert [item["observation_id"] for item in since.json()["observations"]] == [
        "obs-newer"
    ]


def test_equal_timestamps_have_a_deterministic_order(client):
    for identifier in ("obs-b", "obs-a", "obs-c"):
        client.post(
            "/api/v1/telemetry/observations",
            json=observation_payload(observation_id=identifier),
        )

    first_call = client.get("/api/v1/telemetry/observations").json()["observations"]
    second_call = client.get("/api/v1/telemetry/observations").json()["observations"]

    assert [item["observation_id"] for item in first_call] == ["obs-c", "obs-b", "obs-a"]
    assert first_call == second_call


@pytest.mark.parametrize("limit", [0, -1, 501, 100000, "many", 2.5])
def test_unbounded_or_malformed_limits_are_rejected(client, limit):
    response = client.get("/api/v1/telemetry/observations", params={"limit": limit})

    assert response.status_code == 400


def test_listing_since_requires_a_timezone(client):
    response = client.get(
        "/api/v1/telemetry/observations", params={"since": "2026-10-05T10:00:00"}
    )

    assert response.status_code == 400
    assert "timezone" in json.dumps(response.json())


def test_observations_survive_a_process_restart(store, tmp_path):
    store.insert_observation(store_observation())
    restarted = IncidentStore(store.db_path)
    restarted.initialize()

    row = restarted.get_observation("obs-0001")
    assert row is not None
    assert row["avg_latency_ms"] == 42.5
    assert row["error_count"] == 3


def test_store_initialization_creates_schema_and_enables_foreign_keys(tmp_path):
    fresh = IncidentStore(tmp_path / "nested" / "fresh.db")
    fresh.initialize()
    fresh.initialize()  # idempotent

    with fresh._connect() as connection:
        foreign_keys = connection.execute("PRAGMA foreign_keys").fetchone()[0]
        journal_mode = connection.execute("PRAGMA journal_mode").fetchone()[0]
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert foreign_keys == 1
    assert set(tables) >= {
        "telemetry_observations",
        "alerts",
        "incidents",
        "incident_events",
    }
    assert journal_mode.lower() in {"wal", "delete", "memory", "truncate"}


# --- alerts --------------------------------------------------------------------


def test_firing_alert_creates_exactly_one_open_incident(client, store):
    result = start_incident(client)

    assert result["alert_recorded"] is True
    assert result["incident_created"] is True
    incident = result["incident"]
    assert re.fullmatch(r"inc_[0-9a-f-]{36}", incident["incident_id"])
    assert incident["status"] == "OPEN"
    assert incident["severity"] == "high"
    assert incident["service_name"] == "payment_service"
    assert incident["version"] == 1
    assert incident["first_seen_at"] == incident["last_seen_at"]
    assert incident["trigger"] == {
        "alert_id": "alert-0001",
        "condition": "error_rate_pct > 5",
        "summary": "Elevated error rate observed by the payment monitor",
        "observation_id": "obs-0001",
    }
    assert store.count_incidents() == 1

    detail = client.get(f"/api/v1/incidents/{incident['incident_id']}").json()
    assert detail["event_count"] == 1
    assert detail["events"][0]["sequence"] == 1
    assert detail["events"][0]["event_type"] == "incident_created"
    assert detail["events"][0]["status_before"] is None
    assert detail["events"][0]["status_after"] == "OPEN"
    assert detail["events"][0]["actor"] == "system"
    assert detail["referenced_observation_ids"] == ["obs-0001"]


def test_incident_trigger_holds_references_not_telemetry_measurements(client):
    """No measurement value or measurement field name reaches the incident."""
    start_incident(client)

    detail = client.get("/api/v1/incidents").json()["incidents"][0]

    assert set(detail["trigger"]) == {
        "alert_id",
        "condition",
        "summary",
        "observation_id",
    }

    measured_values = [42.5, 15.0, 20, 3, 2.0]  # the seeded observation's numbers
    numeric_leaves = [
        leaf
        for leaf in _json_leaves(detail)
        if isinstance(leaf, (int, float)) and not isinstance(leaf, bool)
    ]
    assert not [leaf for leaf in numeric_leaves if leaf in measured_values]

    field_names = set()
    _collect_field_names(detail, field_names)
    assert field_names.isdisjoint(
        {
            "window_seconds",
            "request_count",
            "error_count",
            "error_rate_pct",
            "avg_latency_ms",
            "avg_success_latency_ms",
            "avg_error_latency_ms",
            "source_run",
        }
    )


def _json_leaves(node):
    if isinstance(node, dict):
        for value in node.values():
            yield from _json_leaves(value)
    elif isinstance(node, list):
        for value in node:
            yield from _json_leaves(value)
    else:
        yield node


def _collect_field_names(node, names: set) -> None:
    if isinstance(node, dict):
        for key, value in node.items():
            names.add(key)
            _collect_field_names(value, names)
    elif isinstance(node, list):
        for value in node:
            _collect_field_names(value, names)


def test_repeated_firing_is_idempotent_and_only_refreshes_last_seen(store):
    seed_observation(store)
    first = store.ingest_alert(alert=store_alert(), now=moment(0))
    second = store.ingest_alert(alert=store_alert(), now=moment(30))

    incident_id = first["incident"]["incident_id"]
    assert second["incident"]["incident_id"] == incident_id
    assert second["action"] == "repeat_firing_refreshed_last_seen"
    assert second["incident_created"] is False
    assert second["alert_recorded"] is False
    assert second["incident"]["version"] == 1
    assert second["incident"]["first_seen_at"] == first["incident"]["first_seen_at"]
    assert second["incident"]["last_seen_at"] > first["incident"]["last_seen_at"]
    assert store.count_incidents() == 1
    assert store.count_incident_events(incident_id) == 1


def test_redelivered_firing_alert_keeps_one_row_per_alert_id(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    store.ingest_alert(alert=store_alert(), now=moment(30))

    with store._connect() as connection:
        alerts = connection.execute("SELECT COUNT(*) FROM alerts").fetchone()[0]
    assert alerts == 1
    assert store.get_alert("alert-0001")["first_seen_at"] == moment(0)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("status", "pending"),
        ("status", "FIRING"),
        ("severity", "urgent"),
        ("severity", ""),
        ("summary", ""),
        ("condition", "  "),
        ("service_name", ""),
        ("alert_id", ""),
        ("labels", {"team": 5}),
        ("labels", {"": "payments"}),
        ("labels", {"team": "x" * 200}),
        ("labels", {f"k{index}": "v" for index in range(40)}),
    ],
)
def test_malformed_alerts_are_rejected(client, field, value):
    response = client.post("/api/v1/alerts", json=alert_payload(**{field: value}))

    assert response.status_code == 400
    assert client.get("/api/v1/incidents").json()["count"] == 0


def test_alert_with_naive_fired_at_is_rejected(client):
    response = client.post(
        "/api/v1/alerts", json=alert_payload(fired_at="2026-10-05T10:00:05")
    )

    assert response.status_code == 400
    assert response.json()["errors"][0]["type"] == "value_error"


def test_alert_with_unknown_observation_cannot_fake_evidence(client, store):
    response = client.post(
        "/api/v1/alerts", json=alert_payload(observation_id="obs-invented")
    )

    assert response.status_code == 404
    assert response.json()["observation_id"] == "obs-invented"
    assert client.get("/api/v1/incidents").json()["count"] == 0
    assert store.get_alert("alert-0001") is None


def test_alert_without_observation_reference_invents_none(client):
    result = start_incident(client, observation_id=None)

    detail = client.get(f"/api/v1/incidents/{result['incident']['incident_id']}").json()
    assert detail["trigger"]["observation_id"] is None
    assert detail["referenced_observation_ids"] == []


def test_conflicting_reuse_of_an_alert_id_is_rejected_without_overwrite(client, store):
    result = start_incident(client)
    incident_id = result["incident"]["incident_id"]

    conflicts = [
        alert_payload(condition="different condition"),
        alert_payload(severity="low"),
        alert_payload(fired_at="2026-10-05T10:00:06+00:00"),
        alert_payload(service_name="checkout_service", observation_id=None),
    ]
    client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(observation_id="obs-0002"),
    )
    conflicts.append(alert_payload(observation_id="obs-0002"))

    for conflicting in conflicts:
        response = client.post("/api/v1/alerts", json=conflicting)
        assert response.status_code == 409, conflicting
        assert response.json()["alert_id"] == "alert-0001"

    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["trigger"]["condition"] == "error_rate_pct > 5"
    assert detail["version"] == 1
    assert detail["event_count"] == 1
    assert store.get_alert("alert-0001")["summary"] == (
        "Elevated error rate observed by the payment monitor"
    )


def test_redelivery_may_refresh_summary_and_labels(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    refreshed = store_alert(summary="Updated summary", labels={"team": "sre"})
    store.ingest_alert(alert=refreshed, now=moment(10))

    stored = store.get_alert("alert-0001")
    assert stored["summary"] == "Updated summary"
    assert stored["labels"] == {"team": "sre"}
    assert stored["first_seen_at"] == moment(0)
    assert stored["last_seen_at"] == moment(10)


def test_resolved_alert_without_a_prior_firing_records_no_incident(client, store):
    response = client.post(
        "/api/v1/alerts", json=alert_payload(status="resolved", observation_id=None)
    )

    assert response.status_code == 201
    body = response.json()
    assert body["incident"] is None
    assert body["incident_created"] is False
    assert body["incident_transition"] == {
        "applied": False,
        "reason": "alert_status_resolved_on_first_delivery",
    }
    assert store.count_incidents() == 0
    assert store.get_alert("alert-0001")["status"] == "resolved"


def test_firing_after_a_resolved_first_delivery_opens_the_incident(client, store):
    """A firing alert always links to an incident, even if 'resolved' arrived first."""
    first = client.post(
        "/api/v1/alerts",
        json=alert_payload(status="resolved", observation_id=None),
    )
    assert first.status_code == 201
    assert first.json()["incident"] is None

    second = client.post(
        "/api/v1/alerts", json=alert_payload(status="firing", observation_id=None)
    )

    # The alert was already recorded, so this delivery created no new alert
    # resource: 200, not 201. The incident creation is still reported in the body.
    assert second.status_code == 200
    body = second.json()
    assert body["alert_recorded"] is False
    assert body["incident_created"] is True
    assert body["incident"]["status"] == "OPEN"
    assert body["incident"]["version"] == 1
    assert body["event"]["sequence"] == 1
    assert body["event"]["event_type"] == "incident_created"
    assert body["incident_transition"] == {"applied": False, "reason": "incident_created_open"}
    assert store.count_incidents() == 1
    assert store.get_alert("alert-0001")["incident_id"] == body["incident"]["incident_id"]


def test_firing_after_the_linked_incident_resolved_never_reopens_it(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    incident_id = store.get_alert("alert-0001")["incident_id"]
    store.transition_incident(
        incident_id=incident_id,
        target_status="INVESTIGATING",
        actor="operator",
        reason=None,
        now=moment(5),
    )
    store.ingest_alert(alert=store_alert(status="resolved"), now=moment(10))
    assert store.get_incident(incident_id)["status"] == "RESOLVED"

    outcome = store.ingest_alert(alert=store_alert(), now=moment(20))

    assert outcome["action"] == "incident_already_resolved"
    assert outcome["incident_created"] is False
    assert outcome["incident_transition"] == {
        "applied": False,
        "reason": "incident_already_resolved",
        "incident_status": "RESOLVED",
    }
    assert store.count_incidents() == 1
    incident = store.get_incident(incident_id)
    assert incident["status"] == "RESOLVED"
    assert incident["version"] == 3
    assert store.count_incident_events(incident_id) == 3
    assert store.get_alert("alert-0001")["incident_id"] == incident_id


# --- incidents and lifecycle ---------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ("INVESTIGATING",),
        ("INVESTIGATING", "ESCALATED"),
        ("INVESTIGATING", "RESOLVED"),
        ("INVESTIGATING", "ESCALATED", "RESOLVED"),
    ],
)
def test_every_permitted_lifecycle_path_applies(client, path):
    created = start_incident(client)
    incident_id = created["incident"]["incident_id"]
    assert created["incident"]["status"] == "OPEN"

    version = 1
    for index, target in enumerate(path):
        response = client.post(
            f"/api/v1/incidents/{incident_id}/transitions",
            json={"target_status": target, "actor": "operator", "reason": "step"},
        )
        assert response.status_code == 200, response.text
        body = response.json()
        version += 1
        assert body["incident"]["status"] == target
        assert body["incident"]["version"] == version
        assert body["event"]["status_after"] == target
        assert body["event"]["actor"] == "operator"
        assert body["event"]["reason"] == "step"

    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert [event["sequence"] for event in detail["events"]] == list(
        range(1, len(path) + 2)
    )
    assert [event["status_after"] for event in detail["events"]] == [
        "OPEN",
        *path,
    ]


def test_lifecycle_table_is_exposed_and_frozen(client):
    response = client.get("/api/v1/incidents/state-machine")

    assert response.status_code == 200
    assert {
        (item["from"], item["to"]) for item in response.json()["allowed_transitions"]
    } == set(ALLOWED_TRANSITIONS)
    assert response.json()["terminal_statuses"] == ["RESOLVED"]


def transition_to(client, incident_id, target, actor="operator"):
    return client.post(
        f"/api/v1/incidents/{incident_id}/transitions",
        json={"target_status": target, "actor": actor},
    )


@pytest.mark.parametrize(
    ("prefix", "bad_target"),
    [
        ((), "RESOLVED"),
        ((), "ESCALATED"),
        ((), "OPEN"),
        (("INVESTIGATING",), "OPEN"),
        (("INVESTIGATING",), "INVESTIGATING"),
        (("INVESTIGATING", "ESCALATED"), "INVESTIGATING"),
        (("INVESTIGATING", "ESCALATED"), "ESCALATED"),
        (("INVESTIGATING", "ESCALATED"), "OPEN"),
        (("INVESTIGATING", "RESOLVED"), "OPEN"),
        (("INVESTIGATING", "RESOLVED"), "RESOLVED"),
    ],
)
def test_invalid_transitions_are_409_and_change_nothing(client, prefix, bad_target):
    incident_id = start_incident(client)["incident"]["incident_id"]
    for step in prefix:
        assert transition_to(client, incident_id, step).status_code == 200

    before = client.get(f"/api/v1/incidents/{incident_id}").json()
    response = transition_to(client, incident_id, bad_target)
    after = client.get(f"/api/v1/incidents/{incident_id}").json()

    assert response.status_code == 409
    expected_before = prefix[-1] if prefix else "OPEN"
    assert response.json()["status_before"] == expected_before
    assert response.json()["target_status"] == bad_target
    assert after == before
    assert after["version"] == 1 + len(prefix)
    assert after["event_count"] == 1 + len(prefix)


@pytest.mark.parametrize("target", ["CLOSED", "open", "", "RESOLVED "])
def test_unknown_statuses_are_rejected_as_malformed_requests(client, target):
    incident_id = start_incident(client)["incident"]["incident_id"]

    response = transition_to(client, incident_id, target)

    assert response.status_code == 400
    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["status"] == "OPEN"
    assert detail["version"] == 1


@pytest.mark.parametrize("actor", ["agent", "human", "admin", "", "SYSTEM"])
def test_only_system_and_operator_may_act(client, actor):
    incident_id = start_incident(client)["incident"]["incident_id"]

    response = transition_to(client, incident_id, "INVESTIGATING", actor=actor)

    assert response.status_code == 400
    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["status"] == "OPEN"
    assert detail["event_count"] == 1


def test_events_are_append_only_and_no_api_route_mutates_history(client):
    incident_id = start_incident(client)["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200
    before = client.get(f"/api/v1/incidents/{incident_id}").json()

    for method in ("delete", "put", "patch"):
        response = getattr(client, method)(f"/api/v1/incidents/{incident_id}")
        assert response.status_code == 405
    assert client.get(f"/api/v1/incidents/{incident_id}/events").status_code == 404

    after = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert after["events"] == before["events"]
    assert after["event_count"] == 2


def test_event_sequence_and_timestamps_are_deterministic(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    incident_id = store.get_alert("alert-0001")["incident_id"]
    for offset, target in enumerate(("INVESTIGATING", "ESCALATED", "RESOLVED"), start=1):
        store.transition_incident(
            incident_id=incident_id,
            target_status=target,
            actor="operator",
            reason=f"step {offset}",
            now=moment(offset * 10),
        )

    events = store.get_incident_events(incident_id)

    assert [event["sequence"] for event in events] == [1, 2, 3, 4]
    assert [event["event_id"] for event in events] == sorted(
        event["event_id"] for event in events
    )
    assert [event["created_at"] for event in events] == [
        moment(0),
        moment(10),
        moment(20),
        moment(30),
    ]
    assert [event["status_before"] for event in events] == [
        None,
        "OPEN",
        "INVESTIGATING",
        "ESCALATED",
    ]
    assert [event["status_after"] for event in events] == [
        "OPEN",
        "INVESTIGATING",
        "ESCALATED",
        "RESOLVED",
    ]


def test_transition_and_history_are_written_atomically(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    incident_id = store.get_alert("alert-0001")["incident_id"]
    _break_event_writes(store, "incident_events")

    from services.incident_service.store import StoreError

    with pytest.raises(StoreError):
        store.transition_incident(
            incident_id=incident_id,
            target_status="INVESTIGATING",
            actor="operator",
            reason="must roll back",
            now=moment(10),
        )

    incident = store.get_incident(incident_id)
    assert incident["status"] == "OPEN"
    assert incident["version"] == 1
    assert store.count_incident_events(incident_id) == 1

    _restore_event_writes(store)
    applied = store.transition_incident(
        incident_id=incident_id,
        target_status="INVESTIGATING",
        actor="operator",
        reason="now permitted",
        now=moment(20),
    )
    assert applied["result"] == "applied"
    assert applied["incident"]["version"] == 2
    assert store.count_incident_events(incident_id) == 2


def test_alert_ingestion_is_atomic_across_alert_incident_and_event(store):
    seed_observation(store)
    _break_event_writes(store, "incident_events")
    from services.incident_service.store import StoreError

    with pytest.raises(StoreError):
        store.ingest_alert(alert=store_alert(), now=moment(0))

    assert store.count_incidents() == 0
    assert store.get_alert("alert-0001") is None

    _restore_event_writes(store)
    result = store.ingest_alert(alert=store_alert(), now=moment(5))
    assert result["action"] == "incident_created"
    assert store.count_incidents() == 1


def test_store_failure_is_a_500_with_structured_logging_and_no_paths(
    client, store, caplog
):
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    _break_event_writes(store, "incident_events")
    try:
        with caplog.at_level("ERROR", logger="ares.incident_service"):
            response = client.post("/api/v1/alerts", json=alert_payload())
    finally:
        _restore_event_writes(store)

    assert response.status_code == 500
    body = response.json()
    assert body["detail"] == "operational store failure"
    assert body["error_type"] == "StoreError"
    assert "data/runtime" not in json.dumps(body)
    assert str(store.db_path) not in json.dumps(body)
    assert any(
        '"event": "store_failure"' in record.getMessage() for record in caplog.records
    )


def test_resolved_alert_resolves_only_when_the_lifecycle_permits(client):
    incident_id = start_incident(client)["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    response = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))

    # Redelivery of the already-recorded alert: no new alert row, so 200.
    assert response.status_code == 200
    assert response.json()["alert_recorded"] is False
    body = response.json()
    assert body["incident_transition"] == {
        "applied": True,
        "reason": "alert_resolved",
        "from": "INVESTIGATING",
        "to": "RESOLVED",
    }
    assert body["incident"]["status"] == "RESOLVED"
    assert body["incident"]["version"] == 3
    assert body["event"]["actor"] == "system"
    assert body["event"]["status_before"] == "INVESTIGATING"


def test_resolved_alert_from_open_is_reported_not_repaired(client):
    result = start_incident(client)
    incident_id = result["incident"]["incident_id"]

    response = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))

    # The alert row already existed (the firing delivery created it), so 200.
    assert response.status_code == 200
    body = response.json()
    assert body["alert_recorded"] is False
    assert body["incident_transition"] == {
        "applied": False,
        "reason": "transition_not_permitted",
        "from": "OPEN",
        "to": "RESOLVED",
    }
    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["status"] == "OPEN"
    assert detail["version"] == 1
    assert detail["event_count"] == 1


def test_repeated_resolved_alerts_stay_idempotent(client):
    incident_id = start_incident(client)["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    first = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))
    second = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))

    assert first.json()["incident_transition"]["applied"] is True
    assert second.json()["incident_transition"] == {
        "applied": False,
        "reason": "already_resolved",
    }
    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    assert detail["status"] == "RESOLVED"
    assert detail["version"] == 3
    assert detail["event_count"] == 3


def test_unknown_incident_is_404_for_reads_and_transitions(client):
    missing = "inc_00000000-0000-0000-0000-000000000000"

    assert client.get(f"/api/v1/incidents/{missing}").status_code == 404
    response = transition_to(client, missing, "INVESTIGATING")
    assert response.status_code == 404
    assert response.json()["incident_id"] == missing


def test_incident_listing_filters_and_orders_by_recent_update(store):
    seed_observation(store)
    store.ingest_alert(
        alert=store_alert(alert_id="alert-a", service_name="payment_service"),
        now=moment(0),
    )
    store.ingest_alert(
        alert=store_alert(
            alert_id="alert-b",
            service_name="checkout_service",
            observation_id=None,
        ),
        now=moment(10),
    )
    store.ingest_alert(
        alert=store_alert(
            alert_id="alert-c",
            service_name="payment_service",
            observation_id=None,
        ),
        now=moment(20),
    )
    oldest = store.get_alert("alert-a")["incident_id"]
    store.transition_incident(
        incident_id=oldest,
        target_status="INVESTIGATING",
        actor="operator",
        reason=None,
        now=moment(30),
    )

    all_incidents = store.list_incidents()
    assert [item["incident_id"] for item in all_incidents][0] == oldest

    by_service = store.list_incidents(service_name="checkout_service")
    assert [item["service_name"] for item in by_service] == ["checkout_service"]

    open_only = store.list_incidents(status="OPEN")
    assert {item["status"] for item in open_only} == {"OPEN"}
    assert len(open_only) == 2

    assert len(store.list_incidents(limit=1)) == 1


def test_incident_listing_bounds_and_unknown_status_filter(client):
    assert client.get("/api/v1/incidents", params={"limit": 501}).status_code == 400
    assert client.get("/api/v1/incidents", params={"limit": 0}).status_code == 400
    response = client.get("/api/v1/incidents", params={"status": "CLOSED"})

    assert response.status_code == 400
    assert response.json()["allowed"] == [
        "ESCALATED",
        "INVESTIGATING",
        "OPEN",
        "RESOLVED",
    ]


def test_incidents_survive_a_process_restart(store):
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    store.transition_incident(
        incident_id=store.get_alert("alert-0001")["incident_id"],
        target_status="INVESTIGATING",
        actor="operator",
        reason="restart check",
        now=moment(10),
    )

    restarted = IncidentStore(store.db_path)
    restarted.initialize()
    incident_id = restarted.get_alert("alert-0001")["incident_id"]
    incident = restarted.get_incident(incident_id)

    assert incident["status"] == "INVESTIGATING"
    assert incident["version"] == 2
    assert [event["sequence"] for event in restarted.get_incident_events(incident_id)] == [
        1,
        2,
    ]
    assert restarted.referenced_observation_ids(incident_id) == ["obs-0001"]


def test_incident_identifiers_are_public_and_unique(store):
    store.ingest_alert(
        alert=store_alert(alert_id="alert-a", observation_id=None), now=moment(0)
    )
    store.ingest_alert(
        alert=store_alert(alert_id="alert-b", observation_id=None), now=moment(1)
    )

    first = store.get_alert("alert-a")["incident_id"]
    second = store.get_alert("alert-b")["incident_id"]
    assert first != second
    for identifier in (first, second):
        assert re.fullmatch(r"inc_[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", identifier)

    with store._connect() as connection:
        rowids = {
            row[0] for row in connection.execute("SELECT rowid FROM incidents")
        }
    assert first not in rowids and second not in rowids
    assert {1, 2} <= rowids


def test_incident_events_never_cross_linked_by_id(store):
    store.ingest_alert(
        alert=store_alert(alert_id="alert-a", observation_id=None), now=moment(0)
    )
    store.ingest_alert(
        alert=store_alert(alert_id="alert-b", observation_id=None), now=moment(1)
    )
    first = store.get_alert("alert-a")["incident_id"]
    second = store.get_alert("alert-b")["incident_id"]

    assert store.count_incident_events(first) == 1
    assert store.count_incident_events(second) == 1
    assert store.get_incident_events(first)[0]["incident_id"] == first


# --- snapshot-consistent incident detail (Objective A) --------------------------


def _assert_detail_is_internally_coherent(detail: dict) -> None:
    """The invariants that only hold when every part came from one snapshot.

    ``detail`` is the store shape returned by ``IncidentStore.get_incident_detail``:
    the incident, its events, the true event count, and the observations it
    references.
    """
    incident = detail["incident"]
    sequences = [event["sequence"] for event in detail["events"]]
    assert sequences == list(range(1, detail["event_count"] + 1))
    assert len(detail["events"]) == detail["event_count"]
    # version starts at 1 with the creation event and advances once per event.
    assert detail["event_count"] == incident["version"]
    assert detail["events"][-1]["status_after"] == incident["status"]
    assert all(
        event["incident_id"] == incident["incident_id"] for event in detail["events"]
    )


def _api_detail_as_store_shape(body: dict) -> dict:
    """View a flat detail response body through the store's detail shape."""
    return {
        "incident": body,
        "events": body["events"],
        "event_count": body["event_count"],
        "referenced_observation_ids": body["referenced_observation_ids"],
    }


def test_detail_response_is_internally_coherent(client):
    created = start_incident(client)
    incident_id = created["incident"]["incident_id"]
    for target in ("INVESTIGATING", "ESCALATED"):
        assert transition_to(client, incident_id, target).status_code == 200

    detail = client.get(f"/api/v1/incidents/{incident_id}").json()

    _assert_detail_is_internally_coherent(_api_detail_as_store_shape(detail))
    assert detail["status"] == "ESCALATED"
    assert [event["status_after"] for event in detail["events"]] == [
        "OPEN",
        "INVESTIGATING",
        "ESCALATED",
    ]
    assert detail["referenced_observation_ids"] == ["obs-0001"]


def test_detail_event_limit_returns_a_coherent_prefix(client):
    created = start_incident(client)
    incident_id = created["incident"]["incident_id"]
    for target in ("INVESTIGATING", "ESCALATED"):
        assert transition_to(client, incident_id, target).status_code == 200

    detail = client.get(
        f"/api/v1/incidents/{incident_id}", params={"event_limit": 1}
    ).json()

    assert detail["event_count"] == 3  # the true total, from the same snapshot
    assert detail["version"] == 3
    assert [event["sequence"] for event in detail["events"]] == [1]
    assert len(detail["events"]) == min(detail["event_count"], 1)


def test_detail_read_uses_one_store_connection(client, store, monkeypatch):
    """One connection means one read transaction, hence one snapshot."""
    created = start_incident(client)
    incident_id = created["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    original_connect = IncidentStore._connect
    opened: list[Path] = []

    @contextmanager
    def counting_connect(self):
        opened.append(self.db_path)
        with original_connect(self) as connection:
            yield connection

    monkeypatch.setattr(IncidentStore, "_connect", counting_connect)
    response = client.get(f"/api/v1/incidents/{incident_id}")

    assert response.status_code == 200
    assert len(opened) == 1
    _assert_detail_is_internally_coherent(_api_detail_as_store_shape(response.json()))


def test_detail_route_reads_only_through_the_detail_boundary(client, store):
    """The route must not assemble a detail response from independent reads."""
    created = start_incident(client)
    incident_id = created["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    class DetailBoundaryStore:
        def __init__(self, inner: IncidentStore) -> None:
            self._inner = inner
            self.calls: list[tuple[str, Any]] = []

        def get_incident_detail(self, incident_id_arg, *, event_limit=50):
            self.calls.append(("get_incident_detail", incident_id_arg))
            return self._inner.get_incident_detail(
                incident_id_arg, event_limit=event_limit
            )

        def _forbidden(self, name):  # pragma: no cover - must never run
            raise AssertionError(f"detail route called {name} outside the boundary")

        def get_incident(self, *args, **kwargs):
            self._forbidden("get_incident")

        def get_incident_events(self, *args, **kwargs):
            self._forbidden("get_incident_events")

        def count_incident_events(self, *args, **kwargs):
            self._forbidden("count_incident_events")

        def referenced_observation_ids(self, *args, **kwargs):
            self._forbidden("referenced_observation_ids")

        def __getattr__(self, name):
            return getattr(self._inner, name)

    proxy = DetailBoundaryStore(store)
    app.dependency_overrides[get_store] = lambda: proxy
    try:
        response = client.get(f"/api/v1/incidents/{incident_id}")
    finally:
        app.dependency_overrides[get_store] = lambda: store

    assert response.status_code == 200
    assert proxy.calls == [("get_incident_detail", incident_id)]
    _assert_detail_is_internally_coherent(_api_detail_as_store_shape(response.json()))


def test_detail_read_is_not_mixed_with_a_concurrent_transition(store, monkeypatch):
    """A transition committed mid-read must be invisible to that response.

    The concurrent write happens after the incident row has been read and before
    the events/count/references are read, which is exactly the window that a
    non-snapshot read pattern would expose.
    """
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    incident_id = store.get_alert("alert-0001")["incident_id"]
    concurrent = IncidentStore(store.db_path)
    triggered: list[bool] = []

    original_fetch_events = IncidentStore._fetch_events

    def fetch_events_after_concurrent_write(self, connection, incident, *, limit=50):
        if not triggered:
            triggered.append(True)
            try:
                concurrent.transition_incident(
                    incident_id=incident,
                    target_status="INVESTIGATING",
                    actor="operator",
                    reason="concurrent writer",
                    now=moment(5),
                )
            except StoreError:  # pragma: no cover - platform without WAL readers
                pytest.skip("platform does not allow a concurrent writer during a read")
        return original_fetch_events(self, connection, incident, limit=limit)

    monkeypatch.setattr(
        IncidentStore, "_fetch_events", fetch_events_after_concurrent_write
    )
    detail = store.get_incident_detail(incident_id)

    # The response is the pre-transition snapshot, in every component.
    assert detail["incident"]["version"] == 1
    assert detail["incident"]["status"] == "OPEN"
    assert detail["event_count"] == 1
    assert [event["sequence"] for event in detail["events"]] == [1]
    assert [event["status_after"] for event in detail["events"]] == ["OPEN"]
    _assert_detail_is_internally_coherent(detail)

    # The concurrent transition did commit, so the reader really was isolated.
    assert triggered == [True]
    assert store.get_incident(incident_id)["version"] == 2
    assert store.get_incident(incident_id)["status"] == "INVESTIGATING"
    assert store.count_incident_events(incident_id) == 2


def test_detail_response_fields_are_unchanged(client):
    detail = client.get(
        f"/api/v1/incidents/{start_incident(client)['incident']['incident_id']}"
    ).json()

    assert set(detail) == {
        "incident_id",
        "service_name",
        "severity",
        "status",
        "trigger",
        "first_seen_at",
        "last_seen_at",
        "created_at",
        "updated_at",
        "version",
        "events",
        "event_count",
        "referenced_observation_ids",
    }
    assert set(detail["events"][0]) == {
        "event_id",
        "incident_id",
        "sequence",
        "event_type",
        "status_before",
        "status_after",
        "actor",
        "reason",
        "created_at",
        "metadata",
    }


def test_unknown_incident_detail_still_404s(client):
    response = client.get("/api/v1/incidents/inc_does-not-exist")

    assert response.status_code == 404
    assert response.json()["incident_id"] == "inc_does-not-exist"


# --- alert creation status semantics (Objective B) ------------------------------


def test_post_alert_status_reflects_whether_a_new_alert_was_created(client, store):
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    payload = alert_payload()

    first = client.post("/api/v1/alerts", json=payload)
    second = client.post("/api/v1/alerts", json=payload)

    assert first.status_code == 201
    assert first.json()["alert_recorded"] is True
    assert first.json()["incident_created"] is True
    assert second.status_code == 200
    assert second.json()["alert_recorded"] is False
    assert second.json()["incident_created"] is False
    assert second.json()["alert"]["alert_id"] == "alert-0001"
    assert store.count_incidents() == 1


def test_duplicate_firing_alert_returns_200_and_creates_one_incident(client, store):
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    payload = alert_payload()
    incident_id = client.post("/api/v1/alerts", json=payload).json()["incident"][
        "incident_id"
    ]

    statuses = [
        client.post("/api/v1/alerts", json=payload).status_code for _ in range(3)
    ]

    assert statuses == [200, 200, 200]
    assert store.count_incidents() == 1
    assert store.count_incident_events(incident_id) == 1


def test_repeated_resolved_alert_is_a_non_creation_response(client, store):
    incident_id = start_incident(client)["incident"]["incident_id"]
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    first = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))
    second = client.post("/api/v1/alerts", json=alert_payload(status="resolved"))

    assert first.status_code == 200  # the firing delivery already recorded it
    assert first.json()["incident_transition"]["applied"] is True
    assert second.status_code == 200
    assert second.json()["alert_recorded"] is False
    assert second.json()["incident_transition"] == {
        "applied": False,
        "reason": "already_resolved",
    }
    assert store.get_incident(incident_id)["version"] == 3


def test_new_resolved_alert_still_creates_the_alert_resource(client, store):
    response = client.post(
        "/api/v1/alerts", json=alert_payload(status="resolved", observation_id=None)
    )

    assert response.status_code == 201
    assert response.json()["alert_recorded"] is True
    assert response.json()["incident"] is None
    assert store.get_alert("alert-0001")["status"] == "resolved"


def test_conflicting_alert_reuse_remains_409_and_never_overwrites(client, store):
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    assert client.post("/api/v1/alerts", json=alert_payload()).status_code == 201

    conflict = client.post(
        "/api/v1/alerts",
        json=alert_payload(service_name="inventory_service", observation_id=None),
    )

    assert conflict.status_code == 409
    assert store.get_alert("alert-0001")["service_name"] == "payment_service"
    assert store.count_incidents() == 1


# --- Docker build context boundary (Objective C) --------------------------------

REPO_ROOT = Path(__file__).resolve().parents[2]


def _dockerignore_rules() -> list[str]:
    """Non-comment, non-blank rules from the repository `.dockerignore`."""
    lines = (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def _excluded_from_docker_context(path: str) -> bool:
    """Whether a repository-relative path is excluded by `.dockerignore`.

    Implements the pattern forms this repository uses (directory prefixes and
    ``*.extension`` suffixes) so the boundary is regression-checked at test
    speed. It is not a reimplementation of Docker's matcher; the authoritative
    check for the shipped image is the container build in CI.
    """
    normalized = path.strip("/")
    for rule in _dockerignore_rules():
        candidate = rule.strip("/")
        if normalized == candidate or normalized.startswith(candidate + "/"):
            return True
        if candidate.startswith("*.") and normalized.endswith(candidate[1:]):
            return True
    return False


@pytest.mark.parametrize(
    "path",
    [
        "data/telemetry/run-2026-10-05.jsonl",
        "data/telemetry/training/phase-0.21/artifact/manifest.json",
        "data/runtime/ares.db",
        "data/runtime/ares.db-wal",
        "data/runtime/ares.db-shm",
    ],
)
def test_docker_context_excludes_local_telemetry_and_runtime_state(path):
    assert _excluded_from_docker_context(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "services/incident_service/main.py",
        "services/incident_service/store.py",
        "services/incident_service/schemas.py",
        "services/incident_service/__init__.py",
        "services/incident_service/requirements.txt",
        "services/anomaly_service/main.py",
        "scripts/payment_telemetry.py",
        "docker-compose.yml",
    ],
)
def test_docker_context_keeps_everything_the_images_need(path):
    assert _excluded_from_docker_context(path) is False


def test_dockerignore_has_no_catch_all_rule():
    assert "*" not in _dockerignore_rules()
    assert "**" not in _dockerignore_rules()


def test_dockerignore_covers_the_git_ignored_local_data_directories():
    rules = _dockerignore_rules()

    assert "data/telemetry/" in rules
    assert "data/runtime/" in rules
    # Both are also Git-ignored, so a local copy never becomes committed content.
    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8")
    assert "/data/telemetry/" in gitignore
    assert "/data/runtime/" in gitignore


# --- metrics -------------------------------------------------------------------


def test_metrics_track_ingestion_alerts_incidents_and_transitions(client):
    # Counters are process-wide, so every assertion is a delta for this test.
    before = counters_snapshot(client)
    before_by_service = client.get("/metrics").json()["telemetry_ingest_by_service"]

    client.post("/api/v1/telemetry/observations", json=observation_payload())
    client.post(
        "/api/v1/telemetry/observations",
        json=observation_payload(avg_latency_ms=77.0),
    )
    client.post("/api/v1/telemetry/observations", json=observation_payload())
    incident_id = start_incident(client)["incident"]["incident_id"]
    transition_to(client, incident_id, "RESOLVED")  # refused: 409
    transition_to(client, incident_id, "INVESTIGATING")

    after = counters_snapshot(client)
    delta = {
        name: after.get(name, 0) - before.get(name, 0) for name in after
    }

    assert delta["ares_incident_telemetry_ingest_attempts_total"] == 4
    assert delta["ares_incident_telemetry_observations_stored_total"] == 1
    assert delta["ares_incident_telemetry_ingest_failures_total"] == 1
    assert delta["ares_incident_telemetry_observation_conflicts_total"] == 1
    assert delta["ares_incident_telemetry_observation_redeliveries_total"] == 2
    assert delta["ares_incident_alerts_received_total"] == 1
    assert delta["ares_incident_incidents_created_total"] == 1
    assert delta["ares_incident_transitions_total"] == 1
    assert delta["ares_incident_invalid_transitions_total"] == 1

    metrics = client.get("/metrics").json()
    assert metrics["service_name"] == "incident-manager"
    assert (
        metrics["telemetry_ingest_by_service"].get("payment_service", 0)
        - before_by_service.get("payment_service", 0)
        == 4
    )


def test_metrics_names_are_namespaced_and_consistent(client):
    client.post("/api/v1/telemetry/observations", json=observation_payload())

    names = counters_snapshot(client)

    assert names
    assert all(name.startswith("ares_incident_") for name in names)
    assert all(re.fullmatch(r"ares_incident_[a-z0-9_.]+", name) for name in names)


# --- helpers for transaction failure injection ---------------------------------


def _break_event_writes(store, table: str) -> None:
    """Make the second write of a transaction fail, to prove atomic rollback."""
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            f"""
            CREATE TRIGGER IF NOT EXISTS block_event_writes
            BEFORE INSERT ON {table}
            BEGIN
                SELECT RAISE(ABORT, 'injected event write failure');
            END
            """
        )


def _restore_event_writes(store) -> None:
    with sqlite3.connect(store.db_path) as connection:
        connection.execute("DROP TRIGGER IF EXISTS block_event_writes")


def test_break_event_writes_helper_is_self_contained(store):
    """Guard for the helper itself, so the atomicity tests cannot silently pass."""
    _break_event_writes(store, "incident_events")
    with pytest.raises(sqlite3.IntegrityError):
        with sqlite3.connect(store.db_path) as connection:
            connection.execute(
                """
                INSERT INTO incident_events (
                    incident_id, sequence, event_type, status_before, status_after,
                    actor, reason, created_at, metadata
                ) VALUES ('inc_x', 1, 'incident_created', NULL, 'OPEN', 'system',
                          NULL, '2026-10-05T10:00:00.000000+00:00', '{}')
                """
            )
    _restore_event_writes(store)
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            """
            INSERT INTO incidents (
                incident_id, service_name, severity, status, trigger_alert_id,
                trigger_condition, trigger_summary, trigger_observation_id,
                first_seen_at, last_seen_at, created_at, updated_at, version
            ) VALUES ('inc_x', 'payment_service', 'high', 'OPEN', 'a', 'c', 's', NULL,
                      '2026-10-05T10:00:00.000000+00:00',
                      '2026-10-05T10:00:00.000000+00:00',
                      '2026-10-05T10:00:00.000000+00:00',
                      '2026-10-05T10:00:00.000000+00:00', 1)
            """
        )
