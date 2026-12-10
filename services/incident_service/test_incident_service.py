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
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import re
import sqlite3
from typing import Any

import pytest
from fastapi.testclient import TestClient

from services.incident_service import main as incident_main
from services.incident_service.main import app, get_store
from services.incident_service.schemas import (
    ALLOWED_TRANSITIONS,
    CORRELATION_INVALID,
    CORRELATION_UNKNOWN,
    CORRELATION_VALID,
    EVIDENCE_FORMAT_VERSION,
    EVIDENCE_NOT_COLLECTED,
    EVIDENCE_NOT_IMPLEMENTED,
    TRIGGER_OBSERVATION_IN_WINDOW,
    TRIGGER_OBSERVATION_NOT_FOUND,
    TRIGGER_OBSERVATION_NOT_REFERENCED,
    TRIGGER_OBSERVATION_OUTSIDE_WINDOW,
)
from services.incident_service.store import (
    DEFAULT_DB_ENV,
    IncidentStore,
    StoreError,
    default_db_path,
    format_utc,
)

SERVICE_MODULE_DIR = Path(incident_main.__file__).parent
SERVICE_SOURCE = sorted(
    path for path in SERVICE_MODULE_DIR.glob("*.py") if not path.name.startswith("test_")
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


def metrics_snapshot(client) -> dict:
    """Full metrics payload including counters and per-service breakdowns."""
    return client.get("/metrics").json()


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
        "hashlib",
        "json",
        "logging",
        "os",
        "pathlib",
        "sqlite3",
        "threading",
        "typing",
        "unicodedata",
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

    Implements the pattern forms this repository uses (directory prefixes,
    ``*.extension`` suffixes, ``name.*`` dotted-name patterns, and ``**/``
    recursive prefixes) so the boundary is regression-checked at test speed.
    It is not a full reimplementation of Docker's matcher; the authoritative
    check for the shipped image is the container build in CI.
    """
    normalized = path.strip("/")
    for rule in _dockerignore_rules():
        candidate = rule.strip("/")
        # ``**/name`` matches ``name`` at any depth.
        if candidate.startswith("**/"):
            target = candidate[3:]
            if normalized == target or normalized.endswith("/" + target):
                return True
            # ``**/name.*`` also covers dotted suffixes at any depth.
            if target.endswith(".*"):
                prefix = target[:-1]
                basename = normalized.rsplit("/", 1)[-1]
                if basename.startswith(prefix):
                    return True
            continue
        if normalized == candidate or normalized.startswith(candidate + "/"):
            return True
        if candidate.startswith("*.") and normalized.endswith(candidate[1:]):
            return True
        # ``name.*`` rules (e.g. ``.env.*``) match any file whose final path
        # component starts with ``name.`` — covering ``.env.local`` anywhere.
        if candidate.endswith(".*"):
            prefix = candidate[:-1]  # e.g. ".env." from ".env.*"
            basename = normalized.rsplit("/", 1)[-1]
            if basename.startswith(prefix):
                return True
        # Bare ``.env`` rule matches any file named exactly ``.env`` at any depth.
        if candidate == ".env":
            basename = normalized.rsplit("/", 1)[-1]
            if basename == ".env":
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


# --- metrics cardinality bound ------------------------------------------------


def test_metrics_cardinality_is_bounded_after_many_distinct_service_names():
    """Per-service metric counters must not grow one key per unbounded caller
    service name. After 200 distinct names, the tracked keys must be capped."""
    from services.incident_service.main import (
        Counters,
        MAX_TRACKED_SERVICE_NAMES,
        OVERFLOW_SERVICE_LABEL,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    # Feed 200 distinct service names.
    for i in range(200):
        c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"svc-{i:04d}")

    snapshot = c.snapshot()
    by_service = snapshot["telemetry_ingest_by_service"]
    # At most MAX_TRACKED_SERVICE_NAMES individual keys plus one overflow.
    assert len(by_service) <= MAX_TRACKED_SERVICE_NAMES + 1
    # The overflow bucket must exist and accumulate counts.
    assert OVERFLOW_SERVICE_LABEL in by_service
    # Total count must equal the number of increments (200).
    assert sum(by_service.values()) == 200
    # The overflow count must be 200 - MAX_TRACKED_SERVICE_NAMES.
    assert by_service[OVERFLOW_SERVICE_LABEL] == 200 - MAX_TRACKED_SERVICE_NAMES
    # No individual overflow service name is retained.
    for name in by_service:
        if name != OVERFLOW_SERVICE_LABEL:
            assert name.startswith("svc-")


def test_metrics_overflow_aggregates_additional_unseen_names():
    """Once the cap is reached, all subsequent new names go to overflow."""
    from services.incident_service.main import (
        Counters,
        MAX_TRACKED_SERVICE_NAMES,
        OVERFLOW_SERVICE_LABEL,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    # Fill exactly the cap.
    for i in range(MAX_TRACKED_SERVICE_NAMES):
        c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"svc-{i:04d}")
    # The cap services each have exactly 1 count; no overflow yet.
    assert len(c.snapshot()["telemetry_ingest_by_service"]) == MAX_TRACKED_SERVICE_NAMES
    assert OVERFLOW_SERVICE_LABEL not in c.snapshot()["telemetry_ingest_by_service"]
    # One more unseen name goes to overflow.
    c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, "svc-overflow")
    by_service = c.snapshot()["telemetry_ingest_by_service"]
    assert by_service[OVERFLOW_SERVICE_LABEL] == 1
    assert len(by_service) == MAX_TRACKED_SERVICE_NAMES + 1


def test_metrics_already_tracked_service_does_not_consume_additional_capacity():
    """Incrementing an already-tracked service does not need new capacity."""
    from services.incident_service.main import (
        Counters,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, "payment_service")
    c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, "payment_service")
    # Same service, so only one key used.
    by_service = c.snapshot()["telemetry_ingest_by_service"]
    assert by_service["payment_service"] == 2
    assert len(by_service) == 1


def test_metrics_overflow_bucket_name_is_reserved():
    """A caller-supplied service_name equal to the overflow label is mapped
    to the overflow bucket, not tracked as an individual service."""
    from services.incident_service.main import (
        Counters,
        OVERFLOW_SERVICE_LABEL,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, OVERFLOW_SERVICE_LABEL)
    by_service = c.snapshot()["telemetry_ingest_by_service"]
    assert by_service[OVERFLOW_SERVICE_LABEL] == 1
    # The literal overflow label is not in the tracked set.
    assert OVERFLOW_SERVICE_LABEL not in c._tracked_services


def test_metrics_cardinality_concurrent_new_names_do_not_exceed_cap():
    """Simultaneous new names from multiple threads must not exceed the cap."""
    import threading as _threading
    from services.incident_service.main import (
        Counters,
        MAX_TRACKED_SERVICE_NAMES,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    barrier = _threading.Barrier(10)

    def feed(offset: int) -> None:
        barrier.wait()
        for i in range(20):
            c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"concurrent-{offset}-{i}")

    threads = [_threading.Thread(target=feed, args=(t,)) for t in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    # 10 threads × 20 names = 200 distinct names.
    by_service = c.snapshot()["telemetry_ingest_by_service"]
    # Tracked individual services must not exceed the cap.
    individual_keys = [k for k in by_service if k != "__other__"]
    assert len(individual_keys) <= MAX_TRACKED_SERVICE_NAMES
    # All 200 increments must be accounted for.
    assert sum(by_service.values()) == 200


def test_metrics_global_counters_are_unaffected_by_per_service_cap():
    """Global ingestion-attempt/stored counters must still increment even
    after the per-service metric cap is reached."""
    from services.incident_service.main import (
        MAX_TRACKED_SERVICE_NAMES,
        Counters,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    # Feed more than the cap.
    for i in range(MAX_TRACKED_SERVICE_NAMES + 50):
        c.increment("ares_incident_telemetry_ingest_attempts_total")
        c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"svc-{i:04d}")

    snap = c.snapshot()
    assert snap["counters"]["ares_incident_telemetry_ingest_attempts_total"] == MAX_TRACKED_SERVICE_NAMES + 50


def test_metrics_concurrent_same_key_increments_are_accurate():
    """Multiple threads incrementing the same service must produce the correct total."""
    import threading as _threading
    from services.incident_service.main import Counters, TELEMETRY_BY_SERVICE_PREFIX

    c = Counters()
    barrier = _threading.Barrier(10)
    per_thread = 100

    def increment_service() -> None:
        barrier.wait()
        for _ in range(per_thread):
            c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, "payment_service")

    threads = [_threading.Thread(target=increment_service) for _ in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    by_service = c.snapshot()["telemetry_ingest_by_service"]
    # 10 threads × 100 increments = 1000 total
    assert by_service["payment_service"] == 10 * per_thread


def test_metrics_concurrent_overflow_aggregation_is_exact():
    """Concurrent overflow increments must aggregate correctly into __other__."""
    import threading as _threading
    from services.incident_service.main import (
        Counters,
        MAX_TRACKED_SERVICE_NAMES,
        OVERFLOW_SERVICE_LABEL,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    # Fill the cap first.
    for i in range(MAX_TRACKED_SERVICE_NAMES):
        c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"svc-{i:04d}")

    barrier = _threading.Barrier(10)
    per_thread = 50

    def increment_overflow(offset: int) -> None:
        barrier.wait()
        for i in range(per_thread):
            # These names are beyond the cap, so they go to overflow.
            c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"overflow-{offset}-{i}")

    threads = [_threading.Thread(target=increment_overflow, args=(t,)) for t in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    by_service = c.snapshot()["telemetry_ingest_by_service"]
    # 10 threads × 50 increments = 500 overflow total
    assert by_service[OVERFLOW_SERVICE_LABEL] == 10 * per_thread
    # Total: 64 individual + 500 overflow = 564
    assert sum(by_service.values()) == MAX_TRACKED_SERVICE_NAMES + 10 * per_thread


def test_metrics_concurrent_registration_respects_cap():
    """Concurrent first-time registrations must not exceed the cardinality cap."""
    import threading as _threading
    from services.incident_service.main import (
        Counters,
        MAX_TRACKED_SERVICE_NAMES,
        TELEMETRY_BY_SERVICE_PREFIX,
    )

    c = Counters()
    barrier = _threading.Barrier(20)

    def register_one(name: str) -> None:
        barrier.wait()
        c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, name)

    # 200 distinct names, registered concurrently.
    threads = [_threading.Thread(target=register_one, args=(f"svc-{i:04d}",)) for i in range(200)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    by_service = c.snapshot()["telemetry_ingest_by_service"]
    individual_keys = [k for k in by_service if k != "__other__"]
    assert len(individual_keys) <= MAX_TRACKED_SERVICE_NAMES
    # All 200 increments must be accounted for.
    assert sum(by_service.values()) == 200


def test_metrics_snapshot_consistent_during_concurrent_updates():
    """Snapshot reads must not raise during concurrent mutations."""
    import threading as _threading
    from services.incident_service.main import Counters, TELEMETRY_BY_SERVICE_PREFIX

    c = Counters()
    stop_event = _threading.Event()
    snapshot_errors: list[Exception] = []
    snapshot_count = [0]

    def writer() -> None:
        for i in range(500):
            c.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, f"svc-{i % 100}")
            if stop_event.is_set():
                break

    def reader() -> None:
        while not stop_event.is_set():
            try:
                snap = c.snapshot()
                # Snapshot must have the expected structure.
                assert isinstance(snap["counters"], dict)
                assert isinstance(snap["telemetry_ingest_by_service"], dict)
                snapshot_count[0] += 1
            except Exception as exc:
                snapshot_errors.append(exc)
                break

    writer_thread = _threading.Thread(target=writer)
    reader_threads = [_threading.Thread(target=reader) for _ in range(4)]

    for t in reader_threads:
        t.start()
    writer_thread.start()

    writer_thread.join()
    stop_event.set()
    for t in reader_threads:
        t.join()

    # No mutation-during-iteration errors.
    assert snapshot_errors == [], f"Snapshot errors: {snapshot_errors}"
    # At least some snapshots were taken.
    assert snapshot_count[0] > 0


def test_overflow_observations_are_persisted_with_original_service_name(client):
    """Metric-cardinality overflow must not discard or corrupt stored telemetry.

    This test submits enough distinct service names to exceed the per-service
    metric cap, then submits an observation from an additional service name.
    The overflow name should be aggregated in metrics but the persisted
    observation must retain the original service name.
    """
    from services.incident_service.main import MAX_TRACKED_SERVICE_NAMES

    # Fill the per-service metric cap with distinct service names.
    for i in range(MAX_TRACKED_SERVICE_NAMES):
        obs = observation_payload(
            observation_id=f"obs-fill-{i:04d}",
            service_name=f"filler-service-{i:04d}",
            source_run=f"run-fill-{i:04d}",
        )
        response = client.post("/api/v1/telemetry/observations", json=obs)
        assert response.status_code == 201

    # Now submit an observation from an overflow service name.
    overflow_service = "overflow-service-xyz"
    overflow_obs = observation_payload(
        observation_id="obs-overflow-xyz",
        service_name=overflow_service,
        source_run="run-overflow-xyz",
    )
    response = client.post("/api/v1/telemetry/observations", json=overflow_obs)
    assert response.status_code == 201

    # The overflow service name should be in metrics under __other__.
    metrics = client.get("/metrics").json()
    assert "__other__" in metrics["telemetry_ingest_by_service"]

    # The persisted observation must retain the original service name.
    fetched = client.get("/api/v1/telemetry/observations/obs-overflow-xyz")
    assert fetched.status_code == 200
    body = fetched.json()
    assert body["service_name"] == overflow_service


# --- Docker context and Compose port hardening --------------------------------


@pytest.mark.parametrize(
    "path",
    [
        ".env",
        ".env.local",
        ".env.production",
        "services/anomaly_service/.env",
        "services/incident_service/.env.local",
        "a/b/c/.env",
        "a/b/c/.env.local",
        "a/b/c/d/.env.production",
    ],
)
def test_docker_context_excludes_environment_files(path):
    assert _excluded_from_docker_context(path) is True


@pytest.mark.parametrize(
    "path",
    [
        "services/anomaly_service/main.py",
        "services/anomaly_service/Dockerfile",
        "services/incident_service/main.py",
        "services/incident_service/Dockerfile",
        "services/payment_service/Dockerfile",
        "schemas/chaos_scenario_schema.json",
        "scripts/payment_telemetry.py",
    ],
)
def test_docker_context_still_keeps_required_build_inputs(path):
    assert _excluded_from_docker_context(path) is False


def test_docker_context_includes_env_ignore_rules():
    rules = _dockerignore_rules()
    assert ".env" in rules
    assert ".env.*" in rules


def test_compose_ports_are_loopback_only():
    """All three Compose services must bind host ports to 127.0.0.1."""
    compose_path = REPO_ROOT / "docker-compose.yml"
    text = compose_path.read_text(encoding="utf-8")
    # Parse the port lines from the YAML using simple text matching.
    port_lines = [
        line.strip()
        for line in text.splitlines()
        if line.strip().startswith('- "') and ":" in line and "ports" not in line
    ]
    # Filter to the service port lines (contain host:container mappings).
    service_ports = [
        line for line in port_lines
        if any(f"{p}:{p}" in line for p in ("8001", "8002", "8003"))
    ]
    assert len(service_ports) == 3
    for line in service_ports:
        assert "127.0.0.1:" in line, f"port line must bind to loopback: {line}"


def test_compose_has_no_unrestricted_host_port_binding():
    """The old unrestricted form (no host IP) must not appear."""
    compose_path = REPO_ROOT / "docker-compose.yml"
    text = compose_path.read_text(encoding="utf-8")
    # None of the three service ports should be in the old "NNNN:NNNN" form.
    for port in ("8001", "8002", "8003"):
        unrestricted = f'"{port}:{port}"'
        assert unrestricted not in text, f"unrestricted port binding found: {unrestricted}"


# --- Phase 0.25: incident evidence snapshot ------------------------------------
#
# The evidence endpoint is read-only, deterministic, bounded, and honest about
# what ARES cannot see. These tests assert those properties rather than only the
# shape of the payload: coherence under concurrency, an unchanged database, no
# model or remediation calls, an explicit availability block for every source,
# and a hash that changes exactly when the evidence content changes.


def recent_observation(*, seconds_offset: float = 0.0, **overrides):
    """Observation payload placed relative to now, so it lands in a live window."""
    moment = datetime.now(timezone.utc) + timedelta(seconds=seconds_offset)
    payload = observation_payload(
        observation_id=f"obs-ev-{abs(int(seconds_offset))}-{overrides.get('service_name', 'payment_service')}",
        observed_at=moment.isoformat(),
    )
    payload.update(overrides)
    return payload


def evidence_for(client, incident_id: str, **params) -> dict:
    response = client.get(f"/api/v1/incidents/{incident_id}/evidence", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def incident_with_evidence(client, *, observations=(), alert_overrides=None, **params):
    """Store observations, open one incident, and return (incident_id, evidence)."""
    for payload in observations:
        assert client.post(
            "/api/v1/telemetry/observations", json=payload
        ).status_code == 201
    overrides = dict(alert_overrides or {})
    if "observation_id" not in overrides and observations:
        overrides["observation_id"] = observations[0]["observation_id"]
    result = client.post("/api/v1/alerts", json=alert_payload(**overrides))
    assert result.status_code == 201, result.text
    incident_id = result.json()["incident"]["incident_id"]
    return incident_id, evidence_for(client, incident_id, **params)


def _database_content_hash(db_path) -> str:
    """Deterministic digest of every stored row, used to prove reads change nothing."""
    digest = hashlib.sha256()
    with sqlite3.connect(db_path) as connection:
        connection.row_factory = sqlite3.Row
        tables = [
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name"
            )
        ]
        for table in tables:
            digest.update(table.encode("utf-8"))
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                digest.update(
                    json.dumps(dict(row), sort_keys=True, default=str).encode("utf-8")
                )
    return digest.hexdigest()


# --- evidence construction ------------------------------------------------------


def test_evidence_snapshot_has_the_versioned_contract(client):
    incident_id, evidence = incident_with_evidence(
        client, observations=[recent_observation()]
    )

    assert set(evidence) == {
        "evidence_format_version",
        "incident",
        "trigger",
        "timeline",
        "telemetry",
        "correlation",
        "availability",
        "limitations",
        "evidence_sha256",
    }
    assert evidence["evidence_format_version"] == EVIDENCE_FORMAT_VERSION == 1
    assert set(evidence["incident"]) == {
        "incident_id",
        "service_name",
        "severity",
        "status",
        "first_seen_at",
        "last_seen_at",
        "created_at",
        "updated_at",
        "version",
    }
    assert evidence["incident"]["incident_id"] == incident_id
    assert evidence["incident"]["status"] == "OPEN"
    assert evidence["incident"]["version"] == 1


def test_evidence_incident_carries_no_diagnosis_fields(client):
    """No diagnosis concept exists anywhere in the evidence document's keys."""
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])

    keys: set[str] = set()
    _collect_field_names(evidence, keys)

    assert keys.isdisjoint(
        {
            "root_cause",
            "confidence",
            "recommended_action",
            "remediation",
            "hypothesis",
            "diagnosis",
            "severity_assessment",
            "causal_evidence",
        }
    )


def test_evidence_trigger_preserves_the_alert_identity(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])

    trigger = evidence["trigger"]
    assert trigger["alert_id"] == "alert-0001"
    assert trigger["alert_status"] == "firing"
    assert trigger["condition"] == "error_rate_pct > 5"
    assert trigger["summary"] == "Elevated error rate observed by the payment monitor"
    assert trigger["severity"] == "high"
    assert trigger["fired_at"].startswith("2026-10-05T10:00:05")
    assert trigger["observation_id"] == "obs-ev-0-payment_service"


def test_evidence_trigger_records_absent_observation_reference_as_null(client):
    _, evidence = incident_with_evidence(
        client, observations=[], alert_overrides={"observation_id": None}
    )

    assert evidence["trigger"]["observation_id"] is None
    assert evidence["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_NOT_REFERENCED
    )
    assert evidence["telemetry"]["trigger_observation"] is None


# --- timeline -------------------------------------------------------------------


def test_evidence_timeline_contains_every_event_in_sequence_order(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    for target in ("INVESTIGATING", "ESCALATED"):
        assert transition_to(client, incident_id, target).status_code == 200

    evidence = evidence_for(client, incident_id)
    events = evidence["timeline"]["events"]

    assert [event["sequence"] for event in events] == [1, 2, 3]
    assert [event["status_after"] for event in events] == [
        "OPEN",
        "INVESTIGATING",
        "ESCALATED",
    ]
    assert events[0]["status_before"] is None
    assert events[0]["event_type"] == "incident_created"
    assert events[0]["actor"] == "system"
    assert [event["actor"] for event in events[1:]] == ["operator", "operator"]
    assert evidence["timeline"]["event_count"] == 3
    assert evidence["timeline"]["truncated"] is False
    assert evidence["incident"]["version"] == 3
    # The timeline never exposes internal row identifiers.
    assert all("event_id" not in event for event in events)


def test_evidence_timeline_matches_the_incident_detail_endpoint(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200

    detail = client.get(f"/api/v1/incidents/{incident_id}").json()
    evidence = evidence_for(client, incident_id)

    assert [(e["sequence"], e["status_after"]) for e in evidence["timeline"]["events"]] == [
        (e["sequence"], e["status_after"]) for e in detail["events"]
    ]
    assert evidence["timeline"]["event_count"] == detail["event_count"]


# --- telemetry selection --------------------------------------------------------


def test_evidence_telemetry_is_selected_by_service_and_window(client):
    other_service = recent_observation(seconds_offset=-30)
    other_service["service_name"] = "inventory_service"
    too_old = recent_observation(seconds_offset=-3600)
    too_old["observation_id"] = "obs-too-old"
    in_window_a = recent_observation(seconds_offset=-60)
    in_window_b = recent_observation(seconds_offset=30)
    in_window_b["observation_id"] = "obs-second"

    _, evidence = incident_with_evidence(
        client,
        observations=[other_service, too_old, in_window_a, in_window_b],
        alert_overrides={"observation_id": in_window_a["observation_id"]},
    )

    selected = [row["observation_id"] for row in evidence["telemetry"]["observations"]]
    assert selected == [in_window_a["observation_id"], "obs-second"]
    assert evidence["telemetry"]["observation_count"] == 2
    assert evidence["telemetry"]["window"]["before_seconds"] == 300
    assert evidence["telemetry"]["window"]["after_seconds"] == 300
    assert evidence["telemetry"]["window"]["anchor"] == "incident.first_seen_at"


def test_evidence_telemetry_ordering_is_deterministic_for_equal_timestamps(client):
    shared = datetime.now(timezone.utc).isoformat()
    identifiers = ["obs-c", "obs-a", "obs-b"]
    observations = [
        observation_payload(
            observation_id=identifier,
            observed_at=shared,
            service_name="payment_service",
        )
        for identifier in identifiers
    ]

    _, evidence = incident_with_evidence(
        client, observations=observations, alert_overrides={"observation_id": "obs-a"}
    )
    second = evidence_for(client, evidence["incident"]["incident_id"])

    assert [
        row["observation_id"] for row in evidence["telemetry"]["observations"]
    ] == ["obs-a", "obs-b", "obs-c"]
    assert evidence["telemetry"]["observations"] == second["telemetry"]["observations"]


def test_evidence_telemetry_observation_fields_are_operational_only(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])

    observation = evidence["telemetry"]["observations"][0]
    assert set(observation) == {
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
    for experimental in (
        "experiment_phase",
        "fault_latency_ms",
        "fault_error_rate_pct",
        "cpu_usage_pct",
        "packet_loss_pct",
        "detector_result",
        "detector_skip_reason",
        "detector_evaluated",
        "received_at",
    ):
        assert experimental not in observation
        assert experimental not in json.dumps(evidence)


def test_evidence_summary_is_arithmetic_over_selected_observations(client):
    first = recent_observation(
        seconds_offset=-60, error_count=2, error_rate_pct=10.0, avg_latency_ms=40.0
    )
    second = recent_observation(
        seconds_offset=30,
        observation_id="obs-sum-2",
        error_count=8,
        error_rate_pct=40.0,
        avg_latency_ms=90.0,
    )

    _, evidence = incident_with_evidence(
        client,
        observations=[first, second],
        alert_overrides={"observation_id": first["observation_id"]},
    )
    summary = evidence["telemetry"]["summary"]

    assert summary["observation_count"] == 2
    assert summary["total_requests"] == 40
    assert summary["total_errors"] == 10
    assert summary["min_error_rate_pct"] == 10.0
    assert summary["max_error_rate_pct"] == 40.0
    assert summary["mean_error_rate_pct"] == 25.0
    assert summary["min_avg_latency_ms"] == 40.0
    assert summary["max_avg_latency_ms"] == 90.0
    assert summary["mean_avg_latency_ms"] == 65.0


def test_evidence_empty_telemetry_is_valid_and_reports_no_measurements(client):
    old = recent_observation(seconds_offset=-7200)
    old["observation_id"] = "obs-ancient"

    _, evidence = incident_with_evidence(
        client, observations=[old], alert_overrides={"observation_id": None}
    )

    assert evidence["telemetry"]["observations"] == []
    assert evidence["telemetry"]["observation_count"] == 0
    summary = evidence["telemetry"]["summary"]
    assert summary["observation_count"] == 0
    assert summary["total_requests"] == 0
    assert summary["total_errors"] == 0
    # Absence of a measurement is null, never a fabricated zero.
    assert summary["mean_error_rate_pct"] is None
    assert summary["mean_avg_latency_ms"] is None
    assert summary["max_error_rate_pct"] is None
    assert evidence["availability"]["metrics"]["available"] is True
    assert (
        evidence["availability"]["metrics"]["reason"]
        == "no observations within requested evidence window"
    )
    assert evidence["correlation"]["status"] == "valid"


# --- trigger observation --------------------------------------------------------


def test_evidence_includes_the_trigger_observation_when_it_is_in_window(client):
    trigger = recent_observation(seconds_offset=-30)

    _, evidence = incident_with_evidence(client, observations=[trigger])

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is True
    assert correlation["trigger_observation_in_window"] is True
    assert correlation["trigger_observation_state"] == TRIGGER_OBSERVATION_IN_WINDOW
    assert evidence["telemetry"]["trigger_observation"]["observation_id"] == (
        trigger["observation_id"]
    )
    assert evidence["telemetry"]["trigger_observation"]["observed_at"] == (
        evidence["telemetry"]["observations"][0]["observed_at"]
    )


def test_evidence_reports_a_trigger_observation_outside_the_window(client):
    outside = recent_observation(seconds_offset=-3600)
    outside["observation_id"] = "obs-outside"

    _, evidence = incident_with_evidence(
        client, observations=[outside], **{"before_seconds": 60}
    )

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is True
    assert correlation["trigger_observation_in_window"] is False
    assert correlation["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_OUTSIDE_WINDOW
    )
    # The identity is still exposed explicitly, even though it is not in the window.
    trigger_observation = evidence["telemetry"]["trigger_observation"]
    assert trigger_observation["observation_id"] == "obs-outside"
    assert trigger_observation["service_name"] == "payment_service"
    assert "obs-outside" not in [
        row["observation_id"] for row in evidence["telemetry"]["observations"]
    ]


def test_evidence_reports_a_referenced_observation_that_is_not_stored(client, store):
    incident_id, _ = incident_with_evidence(
        client, observations=[recent_observation()]
    )
    # Remove the referenced observation to model a missing referenced record.
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            "DELETE FROM telemetry_observations WHERE observation_id = ?",
            ("obs-ev-0-payment_service",),
        )

    evidence = evidence_for(client, incident_id)

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is False
    assert correlation["trigger_observation_state"] == TRIGGER_OBSERVATION_NOT_FOUND
    assert correlation["trigger_observation_matches_incident_service"] == "unknown"
    assert correlation["status"] == CORRELATION_UNKNOWN
    assert correlation["valid_for_investigation"] is False
    assert evidence["telemetry"]["trigger_observation"] is None
    assert any(
        "not stored" in detail for detail in correlation["details"]
    )


# --- trigger observation temporal membership ------------------------------------
#
# ``trigger_observation_in_window`` reports the referenced observation's own
# timestamp relative to the evidence window. It must never be derived from
# membership of the service-filtered telemetry list, because a referenced
# observation can sit inside the window while being absent from that list:
# it can belong to another service, or it can be dropped by the requested
# ``limit``. Those are independent facts and are asserted independently below.


def cross_service_observation(*, seconds_offset: float = -30.0, **overrides):
    """An observation inside the live window but for a different service."""
    payload = recent_observation(
        seconds_offset=seconds_offset, service_name="inventory_service"
    )
    payload.update(overrides)
    return payload


def reposition_observation(store, observation_id: str, observed_at: datetime) -> None:
    """Move one stored observation, so window boundaries can be tested exactly."""
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            "UPDATE telemetry_observations SET observed_at = ? WHERE observation_id = ?",
            (format_utc(observed_at), observation_id),
        )


def test_evidence_cross_service_trigger_inside_the_window_is_present_in_window(client):
    """Cross-service is a correlation failure, not a temporal one."""
    trigger = cross_service_observation(observation_id="obs-cross-inside")

    _, evidence = incident_with_evidence(client, observations=[trigger])

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is True
    assert correlation["trigger_observation_in_window"] is True
    assert correlation["trigger_observation_state"] == TRIGGER_OBSERVATION_IN_WINDOW
    # The service mismatch is still reported, and it still invalidates the linkage.
    assert correlation["trigger_observation_matches_incident_service"] is False
    assert correlation["status"] == CORRELATION_INVALID
    assert correlation["valid_for_investigation"] is False
    # The mismatch is never repaired and the record is never substituted.
    assert evidence["telemetry"]["trigger_observation"]["service_name"] == (
        "inventory_service"
    )
    assert "obs-cross-inside" not in [
        row["observation_id"] for row in evidence["telemetry"]["observations"]
    ]


def test_evidence_cross_service_trigger_outside_the_window_is_present_outside_window(
    client,
):
    trigger = cross_service_observation(
        seconds_offset=-3600, observation_id="obs-cross-outside"
    )

    _, evidence = incident_with_evidence(
        client, observations=[trigger], before_seconds=60
    )

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is True
    assert correlation["trigger_observation_in_window"] is False
    assert correlation["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_OUTSIDE_WINDOW
    )
    assert correlation["trigger_observation_matches_incident_service"] is False
    assert correlation["status"] == CORRELATION_INVALID
    assert correlation["valid_for_investigation"] is False


def test_evidence_trigger_window_state_is_independent_of_service_filtering(client):
    """Same instant, same window: only the service check may differ."""
    same_service = recent_observation(seconds_offset=-30, observation_id="obs-match")
    other_service = cross_service_observation(
        seconds_offset=-30, observation_id="obs-mismatch"
    )

    _, matched = incident_with_evidence(client, observations=[same_service])
    _, mismatched = incident_with_evidence(
        client, observations=[other_service], alert_overrides={"alert_id": "alert-0002"}
    )

    assert matched["correlation"]["trigger_observation_in_window"] is True
    assert mismatched["correlation"]["trigger_observation_in_window"] is True
    assert matched["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_IN_WINDOW
    )
    assert mismatched["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_IN_WINDOW
    )
    assert matched["correlation"]["trigger_observation_matches_incident_service"] is True
    assert (
        mismatched["correlation"]["trigger_observation_matches_incident_service"]
        is False
    )
    assert matched["correlation"]["status"] == CORRELATION_VALID
    assert mismatched["correlation"]["status"] == CORRELATION_INVALID


def test_evidence_trigger_window_state_is_independent_of_the_telemetry_limit(client):
    """Truncation hides rows from the list; it must not rewrite the trigger's time."""
    observations = [
        recent_observation(seconds_offset=offset, observation_id=f"obs-limit-{offset}")
        for offset in (-40, -30, -20, -10)
    ]

    _, evidence = incident_with_evidence(
        client,
        observations=observations,
        alert_overrides={"observation_id": "obs-limit--10"},
        limit=2,
    )

    telemetry = evidence["telemetry"]
    assert telemetry["truncated"] is True
    assert "obs-limit--10" not in [
        row["observation_id"] for row in telemetry["observations"]
    ]
    assert telemetry["trigger_observation"]["observation_id"] == "obs-limit--10"
    assert evidence["correlation"]["trigger_observation_present"] is True
    assert evidence["correlation"]["trigger_observation_in_window"] is True
    assert evidence["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_IN_WINDOW
    )
    assert evidence["correlation"]["status"] == CORRELATION_VALID


def test_evidence_trigger_window_membership_is_inclusive_at_both_boundaries(
    client, store
):
    """Membership is decided on absolute time, inclusive at both endpoints."""
    trigger = recent_observation(seconds_offset=-30, observation_id="obs-boundary")

    incident_id, evidence = incident_with_evidence(client, observations=[trigger])
    window = evidence["telemetry"]["window"]
    window_start = parse_api_timestamp(window["window_start"])
    window_end = parse_api_timestamp(window["window_end"])

    assert evidence["correlation"]["trigger_observation_in_window"] is True

    for boundary, expected_in_window in (
        (window_start, True),
        (window_end, True),
        (window_start - timedelta(microseconds=1), False),
        (window_end + timedelta(microseconds=1), False),
    ):
        reposition_observation(store, "obs-boundary", boundary)
        moved = evidence_for(client, incident_id)

        correlation = moved["correlation"]
        assert correlation["trigger_observation_in_window"] is expected_in_window, (
            f"observed_at={boundary.isoformat()} expected in_window="
            f"{expected_in_window}"
        )
        assert correlation["trigger_observation_state"] == (
            TRIGGER_OBSERVATION_IN_WINDOW
            if expected_in_window
            else TRIGGER_OBSERVATION_OUTSIDE_WINDOW
        )
        # The SQL selection must agree with the classification, or the document
        # would contradict itself.
        selected = [
            row["observation_id"] for row in moved["telemetry"]["observations"]
        ]
        assert ("obs-boundary" in selected) is expected_in_window


def test_evidence_trigger_window_membership_uses_absolute_time_not_string_order(
    client,
):
    """A non-UTC offset expressing the same instant stays inside the window."""
    moment = datetime.now(timezone.utc) - timedelta(seconds=30)
    offset_moment = moment.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert offset_moment.utcoffset() == timedelta(hours=5, minutes=30)
    assert offset_moment.isoformat() != moment.isoformat()

    trigger = observation_payload(
        observation_id="obs-offset",
        observed_at=offset_moment.isoformat(),
    )

    _, evidence = incident_with_evidence(client, observations=[trigger])

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is True
    assert correlation["trigger_observation_in_window"] is True
    assert correlation["trigger_observation_state"] == TRIGGER_OBSERVATION_IN_WINDOW
    # Storage normalises to UTC, so the exposed instant is the same absolute time.
    exposed = parse_api_timestamp(
        evidence["telemetry"]["trigger_observation"]["observed_at"]
    )
    assert exposed == moment


def test_evidence_trigger_observation_state_matrix(client, store):
    """The adversarial matrix: temporal membership and service match are independent.

    Each row states the two checks separately, so an implementation cannot pass by
    collapsing them into one another.
    """
    for index, (service_matches, in_window) in enumerate(
        ((True, True), (True, False), (False, True), (False, False))
    ):
        service = "payment_service" if service_matches else "inventory_service"
        observation_id = f"obs-matrix-{index}"

        _, evidence = incident_with_evidence(
            client,
            observations=[
                recent_observation(
                    seconds_offset=-30.0 if in_window else -3600.0,
                    observation_id=observation_id,
                    service_name=service,
                )
            ],
            alert_overrides={"alert_id": f"alert-matrix-{index}"},
        )

        correlation = evidence["correlation"]
        assert correlation["trigger_observation_present"] is True
        assert correlation["trigger_observation_in_window"] is in_window
        assert correlation["trigger_observation_state"] == (
            TRIGGER_OBSERVATION_IN_WINDOW
            if in_window
            else TRIGGER_OBSERVATION_OUTSIDE_WINDOW
        )
        assert (
            correlation["trigger_observation_matches_incident_service"]
            is service_matches
        )
        assert correlation["status"] == (
            CORRELATION_VALID if service_matches else CORRELATION_INVALID
        )
        assert correlation["valid_for_investigation"] is service_matches
        assert (
            evidence["telemetry"]["trigger_observation"]["observation_id"]
            == observation_id
        )

    # Referenced but no longer stored: explicit, never substituted.
    incident_id, _ = incident_with_evidence(
        client,
        observations=[recent_observation(observation_id="obs-matrix-missing")],
        alert_overrides={"alert_id": "alert-matrix-missing"},
    )
    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            "DELETE FROM telemetry_observations WHERE observation_id = ?",
            ("obs-matrix-missing",),
        )
    correlation = evidence_for(client, incident_id)["correlation"]
    assert correlation["trigger_observation_present"] is False
    assert correlation["trigger_observation_in_window"] is False
    assert correlation["trigger_observation_state"] == TRIGGER_OBSERVATION_NOT_FOUND
    assert correlation["trigger_observation_matches_incident_service"] == "unknown"
    assert correlation["status"] == CORRELATION_UNKNOWN
    assert correlation["valid_for_investigation"] is False

    # No reference at all: nothing to evaluate, so no false claim of presence.
    _, evidence = incident_with_evidence(
        client,
        observations=[recent_observation()],
        alert_overrides={"alert_id": "alert-matrix-none", "observation_id": None},
    )
    correlation = evidence["correlation"]
    assert correlation["trigger_observation_present"] is False
    assert correlation["trigger_observation_in_window"] is False
    assert correlation["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_NOT_REFERENCED
    )
    assert correlation["trigger_observation_matches_incident_service"] == "unknown"
    assert evidence["telemetry"]["trigger_observation"] is None


def test_evidence_zero_width_window_is_a_valid_degenerate_window(client):
    """``before_seconds=0&after_seconds=0`` collapses to the anchor instant."""
    trigger = recent_observation(seconds_offset=-30, observation_id="obs-zero-width")

    incident_id, _ = incident_with_evidence(client, observations=[trigger])
    evidence = evidence_for(client, incident_id, before_seconds=0, after_seconds=0)

    window = evidence["telemetry"]["window"]
    assert window["before_seconds"] == 0
    assert window["after_seconds"] == 0
    assert window["window_start"] == window["window_end"]
    assert window["window_start"] == evidence["incident"]["first_seen_at"]

    telemetry = evidence["telemetry"]
    assert telemetry["observation_count"] == 0
    assert telemetry["truncated"] is False
    assert telemetry["summary"]["mean_error_rate_pct"] is None
    assert telemetry["trigger_observation"]["observation_id"] == "obs-zero-width"
    assert evidence["correlation"]["trigger_observation_present"] is True
    assert evidence["correlation"]["trigger_observation_in_window"] is False
    assert evidence["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_OUTSIDE_WINDOW
    )
    assert evidence["limitations"]["telemetry_truncated"] is False
    assert evidence["availability"]["metrics"] == {
        "available": True,
        "reason": "no observations within requested evidence window",
        "count": 0,
    }


# --- correlation ----------------------------------------------------------------


def test_evidence_correlation_is_valid_when_the_chain_matches(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])

    correlation = evidence["correlation"]
    assert correlation["incident_service_matches_trigger"] is True
    assert correlation["trigger_observation_matches_incident_service"] is True
    assert correlation["observation_count"] == 1
    assert correlation["status"] == CORRELATION_VALID
    assert correlation["valid_for_investigation"] is True
    assert correlation["details"] == []


def test_evidence_correlation_is_invalid_on_a_service_mismatch(client, store):
    mismatched = {
        "observation_id": "obs-wrong-service",
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "service_name": "inventory_service",
        "window_seconds": 2.0,
        "request_count": 5,
        "error_count": 5,
        "error_rate_pct": 100.0,
        "avg_latency_ms": 500.0,
    }
    assert client.post(
        "/api/v1/telemetry/observations", json=mismatched
    ).status_code == 201

    incident_id, _ = incident_with_evidence(
        client, observations=[], alert_overrides={"observation_id": "obs-wrong-service"}
    )
    evidence = evidence_for(client, incident_id)

    correlation = evidence["correlation"]
    assert correlation["trigger_observation_matches_incident_service"] is False
    assert correlation["status"] == CORRELATION_INVALID
    assert correlation["valid_for_investigation"] is False
    assert any("inventory_service" in detail for detail in correlation["details"])
    # The inconsistent record is still exposed for audit, and nothing was repaired.
    assert evidence["telemetry"]["trigger_observation"]["service_name"] == (
        "inventory_service"
    )
    assert store.get_alert("alert-0001")["observation_id"] == "obs-wrong-service"
    assert store.get_incident(incident_id)["version"] == 1
    assert evidence["limitations"]["notes"]
    assert any("not repaired" in note for note in evidence["limitations"]["notes"])


def test_evidence_correlation_is_unknown_when_the_trigger_alert_is_missing(client, store):
    incident_id, _ = incident_with_evidence(
        client, observations=[recent_observation()], alert_overrides={"observation_id": None}
    )
    with sqlite3.connect(store.db_path) as connection:
        connection.execute("DELETE FROM alerts WHERE alert_id = ?", ("alert-0001",))

    evidence = evidence_for(client, incident_id)

    assert evidence["correlation"]["incident_service_matches_trigger"] == "unknown"
    assert evidence["correlation"]["status"] == CORRELATION_UNKNOWN
    assert evidence["correlation"]["valid_for_investigation"] is False
    assert evidence["availability"]["alerts"] == {
        "available": False,
        "reason": "trigger_alert_not_found",
        "count": None,
    }
    # The incident's own recorded trigger fields are still reported.
    assert evidence["trigger"]["alert_id"] == "alert-0001"
    assert evidence["trigger"]["condition"] == "error_rate_pct > 5"


# --- availability ---------------------------------------------------------------


def test_evidence_availability_covers_every_source_explicitly(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])
    availability = evidence["availability"]

    assert set(availability) == {
        "metrics",
        "incident_events",
        "alerts",
        "logs",
        "traces",
        "service_topology",
        "deployment_history",
        "runbooks",
    }
    assert availability["metrics"] == {
        "available": True,
        "reason": None,
        "count": 1,
    }
    assert availability["incident_events"] == {
        "available": True,
        "reason": None,
        "count": 1,
    }
    assert availability["alerts"]["available"] is True
    for source in ("logs", "traces"):
        assert availability[source]["available"] is False
        assert availability[source]["reason"] == EVIDENCE_NOT_COLLECTED
    for source in ("service_topology", "deployment_history", "runbooks"):
        assert availability[source]["available"] is False
        assert availability[source]["reason"] == EVIDENCE_NOT_IMPLEMENTED


def test_evidence_never_fabricates_logs_traces_topology_or_runbooks(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])
    serialized = json.dumps(evidence).lower()

    for fabricated in (
        "trace_id",
        "span_id",
        "log_line",
        "log_entry",
        "deployment_id",
        "dependencies",
        "runbook_url",
        "playbook",
    ):
        assert fabricated not in serialized
    assert set(evidence["limitations"]["not_collected"]) == {
        "logs",
        "traces",
        "service_topology",
        "deployment_history",
        "runbooks",
    }


def test_evidence_limitations_state_the_scope(client):
    _, evidence = incident_with_evidence(client, observations=[recent_observation()])

    notes = " ".join(evidence["limitations"]["notes"])
    assert "no root cause" in notes
    assert "never fabricated" in notes
    assert evidence["limitations"]["telemetry_truncated"] is False
    assert evidence["limitations"]["timeline_truncated"] is False


# --- bounds ---------------------------------------------------------------------


def test_evidence_window_and_limit_bounds_are_enforced(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])

    for params in (
        {"before_seconds": 901},
        {"after_seconds": 901},
        {"before_seconds": -1},
        {"after_seconds": -1},
        {"limit": 101},
        {"limit": 0},
        {"before_seconds": "soon"},
        {"limit": "many"},
    ):
        response = client.get(
            f"/api/v1/incidents/{incident_id}/evidence", params=params
        )
        assert response.status_code == 400, params

    assert client.get(
        f"/api/v1/incidents/{incident_id}/evidence",
        params={"before_seconds": 900, "after_seconds": 900, "limit": 100},
    ).status_code == 200


def test_evidence_telemetry_limit_truncates_explicitly(client):
    observations = [
        recent_observation(seconds_offset=offset, observation_id=f"obs-trunc-{offset}")
        for offset in (-40, -30, -20, -10)
    ]

    _, evidence = incident_with_evidence(
        client,
        observations=observations,
        alert_overrides={"observation_id": "obs-trunc--40"},
        limit=2,
    )

    telemetry = evidence["telemetry"]
    assert telemetry["limit"] == 2
    assert telemetry["truncated"] is True
    assert telemetry["observation_count"] == 2
    assert len(telemetry["observations"]) == 2
    assert evidence["limitations"]["telemetry_truncated"] is True
    assert any("truncated" in note for note in evidence["limitations"]["notes"])
    # The earliest two, in ascending order: truncation is a deterministic prefix.
    assert [row["observation_id"] for row in telemetry["observations"]] == [
        "obs-trunc--40",
        "obs-trunc--30",
    ]


def test_evidence_rejects_an_unknown_incident(client):
    response = client.get("/api/v1/incidents/inc_does-not-exist/evidence")

    assert response.status_code == 404
    assert response.json() == {
        "detail": "unknown incident_id",
        "incident_id": "inc_does-not-exist",
    }
    assert "evidence_sha256" not in response.text


# --- determinism and the evidence hash ------------------------------------------


def test_evidence_hash_is_stable_for_the_same_state_and_parameters(client):
    incident_id, first = incident_with_evidence(client, observations=[recent_observation()])

    second = evidence_for(client, incident_id)
    third = evidence_for(client, incident_id, before_seconds=300, after_seconds=300, limit=50)

    assert first["evidence_sha256"] == second["evidence_sha256"] == third["evidence_sha256"]
    assert len(first["evidence_sha256"]) == 64
    assert all(character in "0123456789abcdef" for character in first["evidence_sha256"])


def test_evidence_hash_changes_when_evidence_changes(client):
    incident_id, first = incident_with_evidence(client, observations=[recent_observation()])

    assert client.post(
        "/api/v1/telemetry/observations",
        json=recent_observation(seconds_offset=45, observation_id="obs-added"),
    ).status_code == 201
    after_observation = evidence_for(client, incident_id)
    assert after_observation["evidence_sha256"] != first["evidence_sha256"]
    assert after_observation["telemetry"]["observation_count"] == 2

    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200
    after_transition = evidence_for(client, incident_id)
    assert after_transition["evidence_sha256"] != after_observation["evidence_sha256"]
    assert after_transition["incident"]["status"] == "INVESTIGATING"
    assert len(after_transition["timeline"]["events"]) == 2


def test_evidence_hash_survives_json_serialization_and_key_order(client):
    """The documented canonical form makes whitespace and key order irrelevant."""
    incident_id, evidence = incident_with_evidence(client, observations=[recent_observation()])
    body = {key: value for key, value in evidence.items() if key != "evidence_sha256"}

    canonical = incident_main.canonical_evidence_json(body)
    assert evidence["evidence_sha256"] == incident_main.evidence_sha256(body)
    assert canonical == incident_main.canonical_evidence_json(json.loads(canonical))
    # The documented canonical form is exactly compact, sorted-key JSON: rebuilding
    # it with the standard library must reproduce the string byte for byte.
    assert canonical == json.dumps(
        json.loads(canonical),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    assert incident_main.evidence_sha256({**body}) == evidence["evidence_sha256"]
    assert incident_main.canonical_evidence_json({"b": 1, "a": 2}) == (
        incident_main.canonical_evidence_json({"a": 2, "b": 1})
    )
    assert evidence_for(client, incident_id)["evidence_sha256"] == (
        evidence["evidence_sha256"]
    )


def test_evidence_body_contains_no_wallclock_or_random_values(client):
    incident_id, first = incident_with_evidence(client, observations=[recent_observation()])
    second = evidence_for(client, incident_id)

    # Only observation-derived and incident-derived timestamps appear, so two
    # reads taken at different moments are byte-identical apart from nothing.
    assert first == second
    assert "generated_at" not in json.dumps(first)
    assert "request_id" not in json.dumps(first)


# --- read-only guarantees -------------------------------------------------------


def test_evidence_read_changes_no_stored_state(client, store):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    assert transition_to(client, incident_id, "INVESTIGATING").status_code == 200
    before = _database_content_hash(store.db_path)

    for _ in range(3):
        assert client.get(f"/api/v1/incidents/{incident_id}/evidence").status_code == 200

    assert _database_content_hash(store.db_path) == before
    incident = store.get_incident(incident_id)
    assert incident["version"] == 2
    assert incident["status"] == "INVESTIGATING"
    assert store.count_incident_events(incident_id) == 2


def test_evidence_read_performs_no_write_statements(client, store, monkeypatch):
    """SQLite itself refuses any write during the read, and the request succeeds."""
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    write_actions = {
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
    }
    denied: list[str] = []

    def deny_writes(action, arg1, arg2, database, trigger):
        if action in write_actions:
            denied.append(f"{action}:{arg1}")
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK

    original_connect = IncidentStore._connect

    @contextmanager
    def guarded_connect(self):
        with original_connect(self) as connection:
            connection.set_authorizer(deny_writes)
            yield connection

    monkeypatch.setattr(IncidentStore, "_connect", guarded_connect)

    response = client.get(f"/api/v1/incidents/{incident_id}/evidence")

    assert response.status_code == 200
    assert response.json()["incident"]["incident_id"] == incident_id
    assert denied == []


def test_evidence_read_uses_one_store_connection(client, store, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    original_connect = IncidentStore._connect
    opened: list[int] = []

    @contextmanager
    def counting_connect(self):
        opened.append(1)
        with original_connect(self) as connection:
            yield connection

    monkeypatch.setattr(IncidentStore, "_connect", counting_connect)

    assert client.get(f"/api/v1/incidents/{incident_id}/evidence").status_code == 200
    assert len(opened) == 1


def test_evidence_read_is_not_mixed_with_a_concurrent_transition(store, monkeypatch):
    """A write committed mid-evidence-read must be invisible to that snapshot."""
    seed_observation(store)
    store.ingest_alert(alert=store_alert(), now=moment(0))
    incident_id = store.get_alert("alert-0001")["incident_id"]
    concurrent = IncidentStore(store.db_path)
    triggered: list[bool] = []
    original = IncidentStore._fetch_observations_in_window

    def fetch_after_concurrent_write(self, connection, **kwargs):
        if not triggered:
            triggered.append(True)
            try:
                concurrent.transition_incident(
                    incident_id=incident_id,
                    target_status="INVESTIGATING",
                    actor="operator",
                    reason="concurrent writer",
                    now=moment(5),
                )
                concurrent.insert_observation(
                    store_observation(observation_id="obs-concurrent")
                )
            except StoreError:  # pragma: no cover - platform without WAL readers
                pytest.skip("platform does not allow a concurrent writer during a read")
        return original(self, connection, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(
            IncidentStore, "_fetch_observations_in_window", fetch_after_concurrent_write
        )
        bundle = store.get_incident_evidence(incident_id, before_seconds=300, after_seconds=300)
        evidence = incident_main.build_evidence_snapshot(
            bundle, before_seconds=300, after_seconds=300, observation_limit=50
        )

    # Everything in the snapshot is the pre-write state.
    assert triggered == [True]
    assert evidence.incident.version == 1
    assert evidence.incident.status == "OPEN"
    assert evidence.timeline.event_count == 1
    assert len(evidence.timeline.events) == 1
    assert evidence.telemetry.observation_count == 1
    assert [
        row["observation_id"] for row in bundle["observations"]
    ] == ["obs-0001"]

    # The concurrent writes did land, so the reader really was isolated.
    assert store.get_incident(incident_id)["version"] == 2
    assert store.count_incident_events(incident_id) == 2
    assert store.get_observation("obs-concurrent") is not None


# --- no model calls, no remediation ---------------------------------------------


def test_evidence_endpoint_imports_no_model_or_execution_library():
    """The service's import surface stays inside a stdlib-plus-FastAPI allowlist."""
    forbidden_roots = {
        "torch",
        "numpy",
        "faiss",
        "transformers",
        "openai",
        "anthropic",
        "requests",
        "httpx",
        "subprocess",
        "os.system",
        "kubernetes",
        "docker",
    }
    imported: set[str] = set()
    for path in SERVICE_SOURCE:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                imported.add(node.module.split(".")[0])

    assert imported.isdisjoint(forbidden_roots), sorted(imported & forbidden_roots)


def test_evidence_endpoint_calls_no_model_or_executor_at_runtime(client, monkeypatch):
    """A live request must not import or invoke any model/remediation path."""
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    # Warm the response path first so only evidence-specific imports could occur.
    assert client.get(f"/api/v1/incidents/{incident_id}/evidence").status_code == 200

    import builtins

    real_import = builtins.__import__
    forbidden = (
        "torch",
        "faiss",
        "transformers",
        "openai",
        "anthropic",
        "subprocess",
        "kubernetes",
        "docker",
    )

    def guarded_import(name, *args, **kwargs):
        if name.split(".")[0] in forbidden:
            raise AssertionError(f"evidence path imported forbidden module: {name}")
        return real_import(name, *args, **kwargs)

    def forbidden_call(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("evidence path attempted an execution action")

    monkeypatch.setattr(builtins, "__import__", guarded_import)

    response = client.get(f"/api/v1/incidents/{incident_id}/evidence")

    assert response.status_code == 200
    assert response.json()["evidence_format_version"] == EVIDENCE_FORMAT_VERSION


# --- OpenAPI documentation ------------------------------------------------------


def test_evidence_endpoint_is_documented_in_openapi(client):
    schema = client.get("/openapi.json").json()
    operation = schema["paths"]["/api/v1/incidents/{incident_id}/evidence"]["get"]
    reference = operation["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    model_name = reference.rsplit("/", 1)[-1]
    properties = schema["components"]["schemas"][model_name]["properties"]

    assert {
        "evidence_format_version",
        "incident",
        "trigger",
        "timeline",
        "telemetry",
        "correlation",
        "availability",
        "limitations",
        "evidence_sha256",
    } <= set(properties)
    parameter_names = {parameter["name"] for parameter in operation["parameters"]}
    assert parameter_names == {"incident_id", "before_seconds", "after_seconds", "limit"}


def test_evidence_reads_are_counted(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    before = counters_snapshot(client).get("ares_incident_evidence_reads_total", 0)

    assert client.get(f"/api/v1/incidents/{incident_id}/evidence").status_code == 200
    assert client.get(f"/api/v1/incidents/{incident_id}/evidence").status_code == 200

    after = counters_snapshot(client).get("ares_incident_evidence_reads_total", 0)
    assert after - before == 2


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


# --- datetime input type enforcement ----------------------------------------
#
# Pydantic's default datetime coercion accepts numeric Unix timestamps and
# numeric strings. The incident service contract requires explicit ISO 8601
# date-time strings with timezone information. These tests reject numeric,
# scientific-notation, and non-string representations for both observed_at and
# fired_at, and prove rejected payloads do not change database state or custom
# route counters.


@pytest.mark.parametrize(
    "invalid_value",
    [
        pytest.param(1696420800, id="numeric-int"),
        pytest.param("1696420800", id="numeric-str"),
        pytest.param(1696420800.5, id="numeric-float"),
        pytest.param(None, id="null"),
        pytest.param(True, id="bool"),
        pytest.param("1.6964208e9", id="numeric-scientific-lower"),
        pytest.param("1.6964208e+9", id="numeric-scientific-explicit-plus"),
        pytest.param("1.6964208e-9", id="numeric-scientific-negative-exponent"),
        pytest.param("-1.6964208e9", id="numeric-scientific-negative-value"),
        pytest.param("+1.6964208E9", id="numeric-scientific-uppercase-e"),
        pytest.param(" 1.6964208e9 ", id="numeric-scientific-surrounding-whitespace"),
    ],
)
def test_observation_rejects_numeric_timestamp_for_observed_at(client, store, invalid_value):
    """observed_at rejects numeric timestamp representations without side effects."""
    before_db = _database_content_hash(store.db_path)
    before_metrics = metrics_snapshot(client)
    payload = {
        "observation_id": "obs_reject_numeric",
        "observed_at": invalid_value,
        "service_name": "payment_service",
        "window_seconds": 10.0,
        "request_count": 100,
        "error_count": 5,
        "error_rate_pct": 5.0,
        "avg_latency_ms": 50.0,
    }
    response = client.post("/api/v1/telemetry/observations", json=payload)
    assert response.status_code == 400, (
        f"Expected 400 for {invalid_value!r}, got {response.status_code}: {response.text}"
    )
    assert store.get_observation("obs_reject_numeric") is None
    assert _database_content_hash(store.db_path) == before_db
    assert metrics_snapshot(client) == before_metrics


@pytest.mark.parametrize(
    "invalid_value",
    [
        pytest.param(1696420800, id="numeric-int"),
        pytest.param("1696420800", id="numeric-str"),
        pytest.param(1696420800.5, id="numeric-float"),
        pytest.param(None, id="null"),
        pytest.param(True, id="bool"),
        pytest.param("1.6964208e9", id="numeric-scientific-lower"),
        pytest.param("1.6964208e+9", id="numeric-scientific-explicit-plus"),
        pytest.param("1.6964208e-9", id="numeric-scientific-negative-exponent"),
        pytest.param("-1.6964208e9", id="numeric-scientific-negative-value"),
        pytest.param("+1.6964208E9", id="numeric-scientific-uppercase-e"),
        pytest.param(" 1.6964208e9 ", id="numeric-scientific-surrounding-whitespace"),
    ],
)
def test_alert_rejects_numeric_timestamp_for_fired_at(client, store, invalid_value):
    """fired_at rejects numeric timestamp representations without side effects."""
    before_db = _database_content_hash(store.db_path)
    before_metrics = metrics_snapshot(client)
    payload = {
        "alert_id": "alert_reject_numeric",
        "status": "firing",
        "service_name": "payment_service",
        "severity": "high",
        "condition": "error_rate > 5%",
        "summary": "High error rate detected",
        "fired_at": invalid_value,
    }
    response = client.post("/api/v1/alerts", json=payload)
    assert response.status_code == 400, (
        f"Expected 400 for {invalid_value!r}, got {response.status_code}: {response.text}"
    )
    assert store.get_alert("alert_reject_numeric") is None
    assert _database_content_hash(store.db_path) == before_db
    assert metrics_snapshot(client) == before_metrics


def test_observation_accepts_valid_utc_observed_at(client, store):
    """Valid UTC timestamps are accepted, persisted, and counted."""
    before_counters = counters_snapshot(client)
    payload = {
        "observation_id": "obs_accept_utc",
        "observed_at": "2026-10-04T12:00:00Z",
        "service_name": "payment_service",
        "window_seconds": 10.0,
        "request_count": 100,
        "error_count": 5,
        "error_rate_pct": 5.0,
        "avg_latency_ms": 50.0,
    }
    response = client.post("/api/v1/telemetry/observations", json=payload)
    assert response.status_code == 201, (
        f"Expected 201 for valid UTC, got {response.status_code}: {response.text}"
    )
    assert store.get_observation("obs_accept_utc") is not None
    after_counters = counters_snapshot(client)
    assert after_counters.get("ares_incident_telemetry_ingest_attempts_total", 0) == before_counters.get("ares_incident_telemetry_ingest_attempts_total", 0) + 1
    assert after_counters.get("ares_incident_telemetry_observations_stored_total", 0) == before_counters.get("ares_incident_telemetry_observations_stored_total", 0) + 1


def test_observation_accepts_valid_offset_observed_at(client, store):
    """Valid offset timestamps are accepted, persisted, and counted."""
    before_counters = counters_snapshot(client)
    payload = {
        "observation_id": "obs_accept_offset",
        "observed_at": "2026-10-04T12:00:00+05:30",
        "service_name": "payment_service",
        "window_seconds": 10.0,
        "request_count": 100,
        "error_count": 5,
        "error_rate_pct": 5.0,
        "avg_latency_ms": 50.0,
    }
    response = client.post("/api/v1/telemetry/observations", json=payload)
    assert response.status_code == 201, (
        f"Expected 201 for valid offset, got {response.status_code}: {response.text}"
    )
    assert store.get_observation("obs_accept_offset") is not None
    after_counters = counters_snapshot(client)
    assert after_counters.get("ares_incident_telemetry_ingest_attempts_total", 0) == before_counters.get("ares_incident_telemetry_ingest_attempts_total", 0) + 1
    assert after_counters.get("ares_incident_telemetry_observations_stored_total", 0) == before_counters.get("ares_incident_telemetry_observations_stored_total", 0) + 1


def test_observation_rejects_naive_observed_at(client, store):
    """A timezone-naive timestamp is rejected without persistence or metric changes."""
    before_db = _database_content_hash(store.db_path)
    before_metrics = metrics_snapshot(client)
    payload = {
        "observation_id": "obs_reject_naive",
        "observed_at": "2026-10-04T12:00:00",
        "service_name": "payment_service",
        "window_seconds": 10.0,
        "request_count": 100,
        "error_count": 5,
        "error_rate_pct": 5.0,
        "avg_latency_ms": 50.0,
    }
    response = client.post("/api/v1/telemetry/observations", json=payload)
    assert response.status_code == 400, (
        f"Expected 400 for naive timestamp, got {response.status_code}: {response.text}"
    )
    assert store.get_observation("obs_reject_naive") is None
    assert _database_content_hash(store.db_path) == before_db
    assert metrics_snapshot(client) == before_metrics


def test_alert_accepts_valid_utc_fired_at(client, store):
    """Valid UTC alert timestamps are accepted, persisted, and counted."""
    before_counters = counters_snapshot(client)
    payload = {
        "alert_id": "alert_accept_utc",
        "status": "firing",
        "service_name": "payment_service",
        "severity": "high",
        "condition": "error_rate > 5%",
        "summary": "High error rate detected",
        "fired_at": "2026-10-04T12:00:00Z",
    }
    response = client.post("/api/v1/alerts", json=payload)
    assert response.status_code == 201, (
        f"Expected 201 for new valid alert, got {response.status_code}: {response.text}"
    )
    assert store.get_alert("alert_accept_utc") is not None
    after_counters = counters_snapshot(client)
    assert after_counters.get("ares_incident_alerts_received_total", 0) == before_counters.get("ares_incident_alerts_received_total", 0) + 1


def test_alert_rejects_naive_fired_at(client, store):
    """A timezone-naive alert timestamp is rejected without side effects."""
    before_db = _database_content_hash(store.db_path)
    before_metrics = metrics_snapshot(client)
    payload = {
        "alert_id": "alert_reject_naive",
        "status": "firing",
        "service_name": "payment_service",
        "severity": "high",
        "condition": "error_rate > 5%",
        "summary": "High error rate detected",
        "fired_at": "2026-10-04T12:00:00",
    }
    response = client.post("/api/v1/alerts", json=payload)
    assert response.status_code == 400, (
        f"Expected 400 for naive timestamp, got {response.status_code}: {response.text}"
    )
    assert store.get_alert("alert_reject_naive") is None
    assert _database_content_hash(store.db_path) == before_db
    assert metrics_snapshot(client) == before_metrics


# --- Phase 0.26 investigation endpoint (Finding F) ----------------------------


def _investigation_for(client, incident_id, **params):
    response = client.get(f"/api/v1/incidents/{incident_id}/investigation", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_investigation_endpoint_success_contract_and_deterministic(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    first = _investigation_for(client, incident_id)
    assert set(first) == {"investigation_format_version","incident_id","evidence_format_version","evidence_sha256","summary","findings","data_sufficiency","evidence_gaps","limitations","investigation_sha256"}
    assert first["incident_id"] == incident_id
    assert first["evidence_format_version"] == EVIDENCE_FORMAT_VERSION == 1
    assert first["investigation_format_version"] == 1
    assert first["evidence_sha256"] and first["investigation_sha256"]
    assert {f["rule_id"] for f in first["findings"]} == {"error-rate-pattern","latency-pattern","joint-metric-pattern"}
    assert "timeline_truncated" in first["data_sufficiency"]
    assert "correlation_valid_for_investigation" in first["data_sufficiency"]
    second = _investigation_for(client, incident_id)
    assert first == second


def test_investigation_unknown_incident_matches_evidence_404(client):
    inv = client.get("/api/v1/incidents/inc_does-not-exist/investigation")
    ev = client.get("/api/v1/incidents/inc_does-not-exist/evidence")
    assert inv.status_code == ev.status_code == 404
    assert inv.json() == ev.json() == {"detail": "unknown incident_id", "incident_id": "inc_does-not-exist"}


def test_investigation_param_validation_matches_evidence(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    for params in ({"before_seconds": 901},{"after_seconds": 901},{"before_seconds": -1},{"limit": 0},{"limit": 101},{"before_seconds": "soon"}):
        inv = client.get(f"/api/v1/incidents/{incident_id}/investigation", params=params)
        ev = client.get(f"/api/v1/incidents/{incident_id}/evidence", params=params)
        assert inv.status_code == ev.status_code == 400, params
    explicit = _investigation_for(client, incident_id, before_seconds=600, after_seconds=120, limit=25)
    assert explicit["data_sufficiency"]["window_before_seconds"] == 600
    assert explicit["data_sufficiency"]["window_after_seconds"] == 120
    default = _investigation_for(client, incident_id)
    assert default["data_sufficiency"]["window_before_seconds"] == 300
    assert default["data_sufficiency"]["window_after_seconds"] == 300


def test_investigation_openapi_contract(client):
    schema = client.get("/openapi.json").json()
    op = schema["paths"]["/api/v1/incidents/{incident_id}/investigation"]["get"]
    ref = op["responses"]["200"]["content"]["application/json"]["schema"]["$ref"]
    assert ref.rsplit("/",1)[-1] == "InvestigationReport"
    params = {p["name"]: p for p in op["parameters"]}
    assert set(params) == {"incident_id","before_seconds","after_seconds","limit"}
    assert params["before_seconds"]["schema"]["maximum"] == 900
    assert params["limit"]["schema"]["maximum"] == 100
    assert params["limit"]["schema"]["minimum"] == 1
    ds = schema["components"]["schemas"]["DataSufficiency"]["properties"]
    assert "timeline_truncated" in ds and "telemetry_truncated" in ds
    assert "correlation_valid_for_investigation" in ds


def test_investigation_read_performs_no_write_statements(client, store, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    write_actions = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE, sqlite3.SQLITE_DROP_TABLE, sqlite3.SQLITE_DROP_INDEX, sqlite3.SQLITE_ALTER_TABLE, sqlite3.SQLITE_CREATE_TABLE, sqlite3.SQLITE_CREATE_INDEX}
    denied = []
    def deny_writes(action, arg1, arg2, database, trigger):
        if action in write_actions:
            denied.append(f"{action}:{arg1}")
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    original_connect = IncidentStore._connect
    @contextmanager
    def guarded_connect(self):
        with original_connect(self) as connection:
            connection.set_authorizer(deny_writes)
            yield connection
    monkeypatch.setattr(IncidentStore, "_connect", guarded_connect)
    response = client.get(f"/api/v1/incidents/{incident_id}/investigation")
    assert response.status_code == 200, response.text
    assert denied == []


def test_investigation_persistent_state_unchanged(client, store):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    before_hash = _database_content_hash(store.db_path)
    before_inc = store.get_incident(incident_id)
    before_events = store.count_incident_events(incident_id)
    before_alert = store.get_alert("alert-0001")
    for _ in range(3):
        assert client.get(f"/api/v1/incidents/{incident_id}/investigation").status_code == 200
    assert _database_content_hash(store.db_path) == before_hash
    after_inc = store.get_incident(incident_id)
    assert (after_inc["version"], after_inc["status"]) == (before_inc["version"], before_inc["status"])
    assert store.count_incident_events(incident_id) == before_events
    assert store.get_alert("alert-0001")["status"] == before_alert["status"]


def test_investigation_uses_one_store_read(client, store, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    calls = []
    original = IncidentStore.get_incident_evidence
    def counting(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)
    monkeypatch.setattr(IncidentStore, "get_incident_evidence", counting)
    assert client.get(f"/api/v1/incidents/{incident_id}/investigation").status_code == 200
    assert len(calls) == 1


def test_investigation_unsupported_version_fails_closed_http(client, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    original = incident_main.build_evidence_snapshot
    def bad_builder(bundle, **kwargs):
        snap = original(bundle, **kwargs)
        return snap.model_copy(update={"evidence_format_version": 2})
    monkeypatch.setattr(incident_main, "build_evidence_snapshot", bad_builder)
    response = client.get(f"/api/v1/incidents/{incident_id}/investigation")
    assert response.status_code == 500, response.text
    body = response.json()
    assert body.get("error_type") == "UnsupportedEvidenceFormatVersion"
    assert "investigation_sha256" not in body and "findings" not in body
    assert "Traceback" not in response.text and "SELECT" not in response.text


def test_investigation_module_has_no_io_imports():
    tree = ast.parse((SERVICE_MODULE_DIR / "investigation.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(a.name.split(".")[0] for a in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint({"subprocess","os","sys","socket","urllib","http","requests","httpx","torch","openai","anthropic"})


# --- Phase 0.26 correlation validity gate (Finding G) ---------------------------
#
# The incident stays readable when the Phase 0.25 correlation is invalid or
# unknown, but the investigation must not classify any before/after metric
# pattern: every metric/joint finding is insufficient_evidence / unknown even
# when enough telemetry exists on both sides.


def _gate_observations():
    """Two same-service observations before ingestion and two after."""
    return [
        recent_observation(
            seconds_offset=-180,
            observation_id="obs-gate-before-1",
            error_rate_pct=2.0,
            avg_latency_ms=100.0,
        ),
        recent_observation(
            seconds_offset=-120,
            observation_id="obs-gate-before-2",
            error_rate_pct=3.0,
            avg_latency_ms=110.0,
        ),
        recent_observation(
            seconds_offset=60,
            observation_id="obs-gate-after-1",
            error_rate_pct=15.0,
            avg_latency_ms=200.0,
        ),
        recent_observation(
            seconds_offset=120,
            observation_id="obs-gate-after-2",
            error_rate_pct=20.0,
            avg_latency_ms=220.0,
        ),
    ]


def _assert_gate_withheld(report, source_status):
    assert report["summary"]["correlation_status"] == source_status
    assert report["data_sufficiency"]["correlation_valid_for_investigation"] is False
    assert report["data_sufficiency"]["sufficient_for_comparison"] is False
    assert {
        report["data_sufficiency"]["observations_before_anchor"],
        report["data_sufficiency"]["observations_after_anchor"],
    } == {2}
    for finding in report["findings"]:
        assert finding["status"] == "insufficient_evidence"
        assert finding["direction"] == "unknown"
    assert any(
        "Metric comparisons are not classified" in limitation
        for limitation in report["limitations"]
    )


def test_investigation_invalid_correlation_withholds_metric_classification(client):
    """Cross-service trigger reference: 200 report, no classified pattern."""
    cross_service = recent_observation(
        seconds_offset=-150,
        service_name="inventory_service",
        observation_id="obs-gate-cross",
    )
    incident_id, evidence = incident_with_evidence(
        client, observations=[cross_service, *_gate_observations()]
    )
    assert evidence["correlation"]["status"] == "invalid"
    assert evidence["correlation"]["valid_for_investigation"] is False

    report = _investigation_for(client, incident_id)
    _assert_gate_withheld(report, "invalid")
    assert any(
        gap.startswith("Correlation invalid") for gap in report["evidence_gaps"]
    )
    assert _investigation_for(client, incident_id) == report


def test_investigation_unknown_correlation_withholds_metric_classification(client, store):
    """Referenced observation deleted: samples suffice, correlation blocks."""
    trigger = recent_observation(
        seconds_offset=-240, observation_id="obs-gate-trigger"
    )
    incident_id, evidence = incident_with_evidence(
        client, observations=[trigger, *_gate_observations()]
    )
    assert evidence["correlation"]["status"] == "valid"

    with sqlite3.connect(store.db_path) as connection:
        connection.execute(
            "DELETE FROM telemetry_observations WHERE observation_id = ?",
            ("obs-gate-trigger",),
        )

    report = _investigation_for(client, incident_id)
    _assert_gate_withheld(report, "unknown")
    assert any(
        gap.startswith("Correlation unknown") for gap in report["evidence_gaps"]
    )
    assert _investigation_for(client, incident_id) == report


def test_investigation_valid_no_reference_keeps_metric_classification(client):
    """The documented not-applicable case is still valid for investigation."""
    incident_id, evidence = incident_with_evidence(
        client,
        observations=_gate_observations(),
        alert_overrides={"observation_id": None},
    )
    assert evidence["correlation"]["status"] == "valid"
    assert evidence["correlation"]["valid_for_investigation"] is True
    assert evidence["correlation"]["trigger_observation_state"] == (
        TRIGGER_OBSERVATION_NOT_REFERENCED
    )
    assert evidence["correlation"][
        "trigger_observation_matches_incident_service"
    ] == "unknown"

    report = _investigation_for(client, incident_id)
    assert report["summary"]["correlation_status"] == "valid"
    assert report["data_sufficiency"]["correlation_valid_for_investigation"] is True
    assert report["data_sufficiency"]["sufficient_for_comparison"] is True
    error_rate = next(
        finding
        for finding in report["findings"]
        if finding["rule_id"] == "error-rate-pattern"
    )
    assert error_rate["status"] == "observed"
    assert error_rate["direction"] == "increasing"
    assert not any(
        gap.startswith(("Correlation invalid", "Correlation unknown"))
        for gap in report["evidence_gaps"]
    )



# --- Phase 0.27 bounded remediation planning endpoint -------------------------


def test_remediation_plan_endpoint_is_deterministic_and_non_executable(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    path = f"/api/v1/incidents/{incident_id}/remediation-plan"
    first_response = client.get(path)
    second_response = client.get(path)

    assert first_response.status_code == second_response.status_code == 200
    first = first_response.json()
    assert first == second_response.json()
    assert set(first) == {
        "remediation_plan_format_version",
        "incident_id",
        "evidence_format_version",
        "evidence_sha256",
        "investigation_format_version",
        "investigation_sha256",
        "status",
        "summary",
        "blocking_reasons",
        "missing_evidence_sources",
        "remediation_authorized",
        "execution_allowed",
        "steps",
        "limitations",
        "remediation_plan_sha256",
    }
    assert first["remediation_plan_format_version"] == 1
    assert first["incident_id"] == incident_id
    assert first["evidence_sha256"] and first["investigation_sha256"]
    assert first["remediation_plan_sha256"]
    assert first["status"] == "blocked"
    assert first["missing_evidence_sources"] == [
        "logs",
        "traces",
        "service_topology",
        "deployment_history",
        "runbooks",
    ]
    assert first["remediation_authorized"] is False
    assert first["execution_allowed"] is False
    assert len(first["steps"]) <= 4
    assert all(step["human_approval_required"] is True for step in first["steps"])
    assert all(step["execution_allowed"] is False for step in first["steps"])
    assert {step["kind"] for step in first["steps"]} == {
        "preserve_evidence",
        "collect_evidence",
        "human_review",
        "hold",
    }


def test_remediation_plan_unknown_incident_matches_other_read_endpoints(client):
    path = "/api/v1/incidents/inc_does-not-exist/remediation-plan"
    response = client.get(path)
    evidence = client.get("/api/v1/incidents/inc_does-not-exist/evidence")
    investigation = client.get("/api/v1/incidents/inc_does-not-exist/investigation")

    assert response.status_code == evidence.status_code == investigation.status_code == 404
    assert response.json() == evidence.json() == investigation.json()


def test_remediation_plan_parameter_validation_matches_investigation(client):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    path = f"/api/v1/incidents/{incident_id}/remediation-plan"
    for params in (
        {"before_seconds": 901},
        {"after_seconds": 901},
        {"before_seconds": -1},
        {"limit": 0},
        {"limit": 101},
        {"before_seconds": "soon"},
    ):
        planned = client.get(path, params=params)
        investigated = client.get(
            f"/api/v1/incidents/{incident_id}/investigation", params=params
        )
        assert planned.status_code == investigated.status_code == 400, params
        assert planned.json() == investigated.json()


def test_remediation_plan_openapi_contract(client):
    schema = client.get("/openapi.json").json()
    operation = schema["paths"][
        "/api/v1/incidents/{incident_id}/remediation-plan"
    ]["get"]
    response_ref = operation["responses"]["200"]["content"]["application/json"][
        "schema"
    ]["$ref"]
    assert response_ref.rsplit("/", 1)[-1] == "RemediationPlan"
    parameters = {p["name"]: p for p in operation["parameters"]}
    assert set(parameters) == {
        "incident_id",
        "before_seconds",
        "after_seconds",
        "limit",
    }
    steps = schema["components"]["schemas"]["RemediationPlanStep"]["properties"]
    assert steps["execution_allowed"]["const"] is False
    assert steps["human_approval_required"]["const"] is True
    plan = schema["components"]["schemas"]["RemediationPlan"]["properties"]
    assert plan["execution_allowed"]["const"] is False
    assert plan["remediation_authorized"]["const"] is False


def test_remediation_plan_read_performs_no_write_statements(
    client, monkeypatch
):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    write_actions = {
        sqlite3.SQLITE_INSERT,
        sqlite3.SQLITE_UPDATE,
        sqlite3.SQLITE_DELETE,
        sqlite3.SQLITE_DROP_TABLE,
        sqlite3.SQLITE_DROP_INDEX,
        sqlite3.SQLITE_ALTER_TABLE,
        sqlite3.SQLITE_CREATE_TABLE,
        sqlite3.SQLITE_CREATE_INDEX,
    }
    denied = []
    original_connect = IncidentStore._connect

    @contextmanager
    def guarded_connect(self):
        with original_connect(self) as connection:
            def deny_writes(action, arg1, arg2, database, trigger):
                if action in write_actions:
                    denied.append(f"{action}:{arg1}")
                    return sqlite3.SQLITE_DENY
                return sqlite3.SQLITE_OK

            connection.set_authorizer(deny_writes)
            yield connection

    monkeypatch.setattr(IncidentStore, "_connect", guarded_connect)
    response = client.get(
        f"/api/v1/incidents/{incident_id}/remediation-plan"
    )
    assert response.status_code == 200, response.text
    assert denied == []


def test_remediation_plan_uses_one_store_read(client, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    calls = []
    original = IncidentStore.get_incident_evidence

    def counting(self, *args, **kwargs):
        calls.append(1)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(IncidentStore, "get_incident_evidence", counting)
    response = client.get(
        f"/api/v1/incidents/{incident_id}/remediation-plan"
    )
    assert response.status_code == 200, response.text
    assert len(calls) == 1


def test_remediation_plan_persistent_state_is_unchanged(client, store):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    before_hash = _database_content_hash(store.db_path)
    before_incident = store.get_incident(incident_id)
    before_events = store.count_incident_events(incident_id)
    before_alert = store.get_alert("alert-0001")

    for _ in range(3):
        response = client.get(
            f"/api/v1/incidents/{incident_id}/remediation-plan"
        )
        assert response.status_code == 200, response.text

    assert _database_content_hash(store.db_path) == before_hash
    after_incident = store.get_incident(incident_id)
    assert (after_incident["version"], after_incident["status"]) == (
        before_incident["version"],
        before_incident["status"],
    )
    assert store.count_incident_events(incident_id) == before_events
    assert store.get_alert("alert-0001")["status"] == before_alert["status"]


def test_remediation_plan_unsupported_evidence_version_fails_closed(client, monkeypatch):
    incident_id, _ = incident_with_evidence(client, observations=[recent_observation()])
    original = incident_main.build_evidence_snapshot

    def bad_builder(bundle, **kwargs):
        snapshot = original(bundle, **kwargs)
        return snapshot.model_copy(update={"evidence_format_version": 2})

    monkeypatch.setattr(incident_main, "build_evidence_snapshot", bad_builder)
    response = client.get(
        f"/api/v1/incidents/{incident_id}/remediation-plan"
    )
    assert response.status_code == 500, response.text
    body = response.json()
    assert body.get("error_type") == "UnsupportedEvidenceFormatVersion"
    assert "remediation_plan_sha256" not in body
    assert "Traceback" not in response.text and "SELECT" not in response.text


def test_remediation_planner_module_has_no_io_imports():
    tree = ast.parse(
        (SERVICE_MODULE_DIR / "remediation_planning.py").read_text(
            encoding="utf-8"
        )
    )
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert imported.isdisjoint(
        {
            "subprocess",
            "os",
            "sys",
            "socket",
            "urllib",
            "http",
            "requests",
            "httpx",
            "torch",
            "openai",
            "anthropic",
        }
    )
