"""SQLite persistence for the Phase 0.24 operational state layer.

All SQL lives here; route handlers never build statements. The store is the
transaction boundary for the invariants that matter:

* an incident and its first event are written in one transaction;
* a lifecycle transition and its event are written in one transaction;
* a transition is validated against the explicit lifecycle inside the write
  transaction, so a concurrent request can never slip an invalid state change in;
* an alert redelivery is idempotent: one ``alert_id`` maps to at most one
  incident row, and incompatible reuse of an alert identity is rejected.

SQLite is configured for concurrent API access with foreign keys enabled, a
busy timeout, and WAL journaling, and every write runs in an explicit
``BEGIN IMMEDIATE`` transaction. Connections are created per call and always
closed, so no connection state leaks between requests.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sqlite3
import uuid
from typing import Any

from services.incident_service.schemas import (
    DEFAULT_EVENT_LIMIT,
    DEFAULT_EVIDENCE_AFTER_SECONDS,
    DEFAULT_EVIDENCE_BEFORE_SECONDS,
    DEFAULT_EVIDENCE_LIMIT,
    EVENT_INCIDENT_CREATED,
    EVENT_STATUS_TRANSITION,
    MAX_EVENT_LIMIT,
    TERMINAL_STATUSES,
    Actor,
    can_transition,
)

#: Default development database, relative to the repository root. Git-ignored.
DEFAULT_DB_ENV = "ARES_INCIDENT_DB_PATH"
DEFAULT_DB_PATH = "data/runtime/ares.db"

BUSY_TIMEOUT_SECONDS = 5.0

SCHEMA_STATEMENTS: tuple[str, ...] = (
    """
    CREATE TABLE IF NOT EXISTS telemetry_observations (
        observation_id TEXT PRIMARY KEY,
        observed_at TEXT NOT NULL,
        service_name TEXT NOT NULL,
        window_seconds REAL NOT NULL,
        request_count INTEGER NOT NULL,
        error_count INTEGER NOT NULL,
        error_rate_pct REAL NOT NULL,
        avg_latency_ms REAL NOT NULL,
        avg_success_latency_ms REAL,
        avg_error_latency_ms REAL,
        source_run TEXT,
        received_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_telemetry_observed_at
        ON telemetry_observations (observed_at DESC, observation_id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_telemetry_service_observed_at
        ON telemetry_observations (service_name, observed_at DESC, observation_id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS incidents (
        incident_id TEXT PRIMARY KEY,
        service_name TEXT NOT NULL,
        severity TEXT NOT NULL
            CHECK (severity IN ('low', 'medium', 'high', 'critical')),
        status TEXT NOT NULL
            CHECK (status IN ('OPEN', 'INVESTIGATING', 'ESCALATED', 'RESOLVED')),
        trigger_alert_id TEXT NOT NULL,
        trigger_condition TEXT NOT NULL,
        trigger_summary TEXT NOT NULL,
        trigger_observation_id TEXT,
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL,
        version INTEGER NOT NULL CHECK (version >= 1)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_incidents_updated_at
        ON incidents (updated_at DESC, incident_id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_incidents_service_updated_at
        ON incidents (service_name, updated_at DESC, incident_id DESC)
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_incidents_status_updated_at
        ON incidents (status, updated_at DESC, incident_id DESC)
    """,
    """
    CREATE TABLE IF NOT EXISTS alerts (
        alert_id TEXT PRIMARY KEY,
        status TEXT NOT NULL CHECK (status IN ('firing', 'resolved')),
        service_name TEXT NOT NULL,
        severity TEXT NOT NULL
            CHECK (severity IN ('low', 'medium', 'high', 'critical')),
        condition TEXT NOT NULL,
        summary TEXT NOT NULL,
        fired_at TEXT NOT NULL,
        observation_id TEXT,
        labels TEXT NOT NULL,
        incident_id TEXT REFERENCES incidents (incident_id),
        first_seen_at TEXT NOT NULL,
        last_seen_at TEXT NOT NULL
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_alerts_incident
        ON alerts (incident_id)
    """,
    """
    CREATE TABLE IF NOT EXISTS incident_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        incident_id TEXT NOT NULL REFERENCES incidents (incident_id),
        sequence INTEGER NOT NULL CHECK (sequence >= 1),
        event_type TEXT NOT NULL,
        status_before TEXT,
        status_after TEXT NOT NULL,
        actor TEXT NOT NULL CHECK (actor IN ('system', 'operator')),
        reason TEXT,
        created_at TEXT NOT NULL,
        metadata TEXT NOT NULL,
        UNIQUE (incident_id, sequence)
    )
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_incident_events_sequence
        ON incident_events (incident_id, sequence)
    """,
)

#: Columns that identify an alert. A redelivery may refresh mutable detail
#: (summary, labels, last_seen_at) but may never contradict the recorded
#: identity of the alert, which includes where it came from, what fired, when,
#: how severe it was, and which observation it referenced.
ALERT_IDENTITY_COLUMNS = (
    "service_name",
    "condition",
    "fired_at",
    "severity",
    "observation_id",
)


class StoreError(RuntimeError):
    """A persistence failure that must surface as a 500, never as silence."""


class ObservationConflict(StoreError):
    """An existing ``observation_id`` was reused with different measurements."""


class AlertIdentityConflict(StoreError):
    """An existing ``alert_id`` was reused with an incompatible identity."""


class UnknownObservation(StoreError):
    """An alert referenced an observation that is not stored."""


def format_utc(moment: datetime) -> str:
    """Fixed-width UTC representation; lexical order equals chronological order."""
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f+00:00")


def parse_utc(text: str) -> datetime:
    return datetime.fromisoformat(text)


def default_db_path() -> Path:
    """Database path from the environment, defaulting to the ignored runtime dir."""
    import os

    configured = os.environ.get(DEFAULT_DB_ENV)
    if configured:
        return Path(configured)
    project_root = Path(__file__).resolve().parents[2]
    return project_root / DEFAULT_DB_PATH


def _json_text(value: Mapping[str, Any]) -> str:
    return json.dumps(dict(value), sort_keys=True, separators=(",", ":"))


def _observation_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "observation_id": row["observation_id"],
        "observed_at": parse_utc(row["observed_at"]),
        "service_name": row["service_name"],
        "window_seconds": row["window_seconds"],
        "request_count": row["request_count"],
        "error_count": row["error_count"],
        "error_rate_pct": row["error_rate_pct"],
        "avg_latency_ms": row["avg_latency_ms"],
        "avg_success_latency_ms": row["avg_success_latency_ms"],
        "avg_error_latency_ms": row["avg_error_latency_ms"],
        "source_run": row["source_run"],
        "received_at": parse_utc(row["received_at"]),
    }


def _alert_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "alert_id": row["alert_id"],
        "status": row["status"],
        "service_name": row["service_name"],
        "severity": row["severity"],
        "condition": row["condition"],
        "summary": row["summary"],
        "fired_at": parse_utc(row["fired_at"]),
        "observation_id": row["observation_id"],
        "labels": json.loads(row["labels"]),
        "incident_id": row["incident_id"],
        "first_seen_at": parse_utc(row["first_seen_at"]),
        "last_seen_at": parse_utc(row["last_seen_at"]),
    }


def _incident_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "incident_id": row["incident_id"],
        "service_name": row["service_name"],
        "severity": row["severity"],
        "status": row["status"],
        "trigger": {
            "alert_id": row["trigger_alert_id"],
            "condition": row["trigger_condition"],
            "summary": row["trigger_summary"],
            "observation_id": row["trigger_observation_id"],
        },
        "first_seen_at": parse_utc(row["first_seen_at"]),
        "last_seen_at": parse_utc(row["last_seen_at"]),
        "created_at": parse_utc(row["created_at"]),
        "updated_at": parse_utc(row["updated_at"]),
        "version": row["version"],
    }


def _event_row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "event_id": row["event_id"],
        "incident_id": row["incident_id"],
        "sequence": row["sequence"],
        "event_type": row["event_type"],
        "status_before": row["status_before"],
        "status_after": row["status_after"],
        "actor": row["actor"],
        "reason": row["reason"],
        "created_at": parse_utc(row["created_at"]),
        "metadata": json.loads(row["metadata"]),
    }


def _is_terminal(incident: Mapping[str, Any] | None) -> bool:
    return incident is not None and incident["status"] in TERMINAL_STATUSES


def new_incident_id() -> str:
    """Server-generated public incident identifier; never a database row id."""
    return f"inc_{uuid.uuid4()}"


class IncidentStore:
    """Small repository layer over one SQLite file."""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else default_db_path()
        self._initialized = False

    # --- connection and schema -------------------------------------------------

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        try:
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
            connection = sqlite3.connect(
                self.db_path, timeout=BUSY_TIMEOUT_SECONDS, isolation_level=None
            )
        except (OSError, sqlite3.Error) as exc:  # pragma: no cover - env dependent
            raise StoreError(f"database is not reachable: {exc}") from exc
        try:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute(f"PRAGMA busy_timeout = {int(BUSY_TIMEOUT_SECONDS * 1000)}")
            try:
                connection.execute("PRAGMA journal_mode = WAL")
            except sqlite3.Error:
                # WAL is a best-effort concurrency improvement; the default
                # journal still keeps the store correct where it is unsupported.
                pass
            yield connection
        finally:
            connection.close()

    @contextmanager
    def _write(self, connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
        """One explicit write transaction; rolled back on any failure."""
        connection.execute("BEGIN IMMEDIATE")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")

    @contextmanager
    def _read(self, connection: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
        """One deferred read transaction: every statement sees one snapshot.

        Without this, each ``SELECT`` would be its own implicit transaction and a
        concurrent commit could land between them, so a detail response could mix
        an incident row from one version with events from another. A deferred
        transaction takes its read snapshot at the first read and holds it until
        ``COMMIT``, which is exactly the coherence a detail response needs.
        """
        connection.execute("BEGIN DEFERRED")
        try:
            yield connection
        except BaseException:
            connection.execute("ROLLBACK")
            raise
        else:
            connection.execute("COMMIT")

    def initialize(self) -> None:
        """Create the schema if absent; idempotent and safe to call repeatedly."""
        try:
            with self._connect() as connection:
                with self._write(connection):
                    for statement in SCHEMA_STATEMENTS:
                        connection.execute(statement)
        except sqlite3.Error as exc:
            raise StoreError(f"could not initialize the operational store: {exc}") from exc
        self._initialized = True

    def usable(self) -> bool:
        """Whether the store can be initialized and read right now."""
        try:
            if not self._initialized:
                self.initialize()
            with self._connect() as connection:
                connection.execute("SELECT 1").fetchone()
                connection.execute(
                    "SELECT COUNT(*) FROM telemetry_observations"
                ).fetchone()
        except (StoreError, sqlite3.Error):
            return False
        return True

    def _ensure_initialized(self) -> None:
        if not self._initialized:
            self.initialize()

    # --- telemetry ------------------------------------------------------------

    def insert_observation(
        self, observation: Mapping[str, Any]
    ) -> tuple[dict[str, Any], bool]:
        """Store one observation; return ``(row, created)``.

        Redelivery of the same ``observation_id`` with identical measurements is a
        deterministic no-op. Reusing an identifier with different measurements is
        a conflict: operational history is never rewritten.
        """
        self._ensure_initialized()
        stored = {
            "observation_id": observation["observation_id"],
            "observed_at": format_utc(observation["observed_at"]),
            "service_name": observation["service_name"],
            "window_seconds": float(observation["window_seconds"]),
            "request_count": int(observation["request_count"]),
            "error_count": int(observation["error_count"]),
            "error_rate_pct": float(observation["error_rate_pct"]),
            "avg_latency_ms": float(observation["avg_latency_ms"]),
            "avg_success_latency_ms": observation.get("avg_success_latency_ms"),
            "avg_error_latency_ms": observation.get("avg_error_latency_ms"),
            "source_run": observation.get("source_run"),
            "received_at": format_utc(observation.get("received_at") or datetime.now(timezone.utc)),
        }
        identity = (
            stored["observed_at"],
            stored["service_name"],
            stored["window_seconds"],
            stored["request_count"],
            stored["error_count"],
            stored["error_rate_pct"],
            stored["avg_latency_ms"],
            stored["avg_success_latency_ms"],
            stored["avg_error_latency_ms"],
            stored["source_run"],
        )
        try:
            with self._connect() as connection:
                with self._write(connection):
                    existing = connection.execute(
                        "SELECT * FROM telemetry_observations WHERE observation_id = ?",
                        (stored["observation_id"],),
                    ).fetchone()
                    if existing is not None:
                        observed = _observation_row_to_dict(existing)
                        observed_identity = (
                            format_utc(observed["observed_at"]),
                            observed["service_name"],
                            float(observed["window_seconds"]),
                            int(observed["request_count"]),
                            int(observed["error_count"]),
                            float(observed["error_rate_pct"]),
                            float(observed["avg_latency_ms"]),
                            observed["avg_success_latency_ms"],
                            observed["avg_error_latency_ms"],
                            observed["source_run"],
                        )
                        if observed_identity != identity:
                            raise ObservationConflict(
                                f"observation_id {stored['observation_id']!r} already "
                                "exists with different measurements"
                            )
                        return observed, False
                    connection.execute(
                        """
                        INSERT INTO telemetry_observations (
                            observation_id, observed_at, service_name, window_seconds,
                            request_count, error_count, error_rate_pct, avg_latency_ms,
                            avg_success_latency_ms, avg_error_latency_ms, source_run,
                            received_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            stored["observation_id"],
                            stored["observed_at"],
                            stored["service_name"],
                            stored["window_seconds"],
                            stored["request_count"],
                            stored["error_count"],
                            stored["error_rate_pct"],
                            stored["avg_latency_ms"],
                            stored["avg_success_latency_ms"],
                            stored["avg_error_latency_ms"],
                            stored["source_run"],
                            stored["received_at"],
                        ),
                    )
                    row = connection.execute(
                        "SELECT * FROM telemetry_observations WHERE observation_id = ?",
                        (stored["observation_id"],),
                    ).fetchone()
                    return _observation_row_to_dict(row), True
        except sqlite3.Error as exc:
            raise StoreError(f"could not store the observation: {exc}") from exc

    def get_observation(self, observation_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM telemetry_observations WHERE observation_id = ?",
                (observation_id,),
            ).fetchone()
        return None if row is None else _observation_row_to_dict(row)

    def has_observation(self, observation_id: str) -> bool:
        return self.get_observation(observation_id) is not None

    def list_observations(
        self,
        *,
        service_name: str | None = None,
        since: datetime | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self._ensure_initialized()
        clauses: list[str] = []
        parameters: list[Any] = []
        if service_name is not None:
            clauses.append("service_name = ?")
            parameters.append(service_name)
        if since is not None:
            clauses.append("observed_at >= ?")
            parameters.append(format_utc(since))
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(int(limit))
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM telemetry_observations
                {where}
                ORDER BY observed_at DESC, observation_id DESC
                LIMIT ?
                """,
                tuple(parameters),
            ).fetchall()
        return [_observation_row_to_dict(row) for row in rows]

    # --- alerts and incidents --------------------------------------------------

    def ingest_alert(
        self,
        *,
        alert: Mapping[str, Any],
        now: datetime,
        incident_id_factory=new_incident_id,
    ) -> dict[str, Any]:
        """Record an alert and apply only the transitions the lifecycle permits.

        Returns a structured outcome (never raises for lifecycle refusals):
        ``action`` is one of ``incident_created``, ``incident_resolved``,
        ``incident_updated``, ``transition_not_permitted``, ``already_resolved``,
        ``recorded_without_incident``.
        """
        self._ensure_initialized()
        fired_at = format_utc(alert["fired_at"])
        now_text = format_utc(now)
        reference = alert.get("observation_id")
        try:
            with self._connect() as connection:
                with self._write(connection):
                    if reference is not None:
                        known = connection.execute(
                            "SELECT 1 FROM telemetry_observations WHERE observation_id = ?",
                            (reference,),
                        ).fetchone()
                        if known is None:
                            raise UnknownObservation(
                                f"observation_id {reference!r} is not a stored observation"
                            )
                    existing = connection.execute(
                        "SELECT * FROM alerts WHERE alert_id = ?", (alert["alert_id"],)
                    ).fetchone()
                    if existing is not None:
                        return self._redeliver_alert(
                            connection,
                            existing=existing,
                            alert=alert,
                            fired_at=fired_at,
                            now_text=now_text,
                            incident_id_factory=incident_id_factory,
                        )
                    return self._create_alert_and_incident(
                        connection,
                        alert=alert,
                        fired_at=fired_at,
                        now_text=now_text,
                        incident_id_factory=incident_id_factory,
                    )
        except sqlite3.Error as exc:
            raise StoreError(f"could not record the alert: {exc}") from exc

    def _open_incident_for_alert(
        self,
        connection: sqlite3.Connection,
        *,
        alert: Mapping[str, Any],
        now_text: str,
        incident_id_factory,
    ) -> str:
        """Insert an OPEN incident plus its creation event; return its id."""
        incident_id = incident_id_factory()
        connection.execute(
                """
                INSERT INTO incidents (
                    incident_id, service_name, severity, status, trigger_alert_id,
                    trigger_condition, trigger_summary, trigger_observation_id,
                    first_seen_at, last_seen_at, created_at, updated_at, version
                ) VALUES (?, ?, ?, 'OPEN', ?, ?, ?, ?, ?, ?, ?, ?, 1)
                """,
                (
                    incident_id,
                    alert["service_name"],
                    alert["severity"],
                    alert["alert_id"],
                    alert["condition"],
                    alert["summary"],
                    alert.get("observation_id"),
                    now_text,
                    now_text,
                    now_text,
                    now_text,
                ),
            )
        connection.execute(
            """
            INSERT INTO incident_events (
                incident_id, sequence, event_type, status_before, status_after,
                actor, reason, created_at, metadata
            ) VALUES (?, 1, ?, NULL, 'OPEN', 'system', ?, ?, ?)
            """,
            (
                incident_id,
                EVENT_INCIDENT_CREATED,
                "incident created from a firing alert",
                now_text,
                _json_text(
                    {
                        "alert_id": alert["alert_id"],
                        "severity": alert["severity"],
                        "condition": alert["condition"],
                        "observation_id": alert.get("observation_id"),
                    }
                ),
            ),
        )
        return incident_id

    def _create_alert_and_incident(
        self,
        connection: sqlite3.Connection,
        *,
        alert: Mapping[str, Any],
        fired_at: str,
        now_text: str,
        incident_id_factory,
    ) -> dict[str, Any]:
        incident_id: str | None = None
        if alert["status"] == "firing":
            incident_id = self._open_incident_for_alert(
                connection,
                alert=alert,
                now_text=now_text,
                incident_id_factory=incident_id_factory,
            )
        connection.execute(
            """
            INSERT INTO alerts (
                alert_id, status, service_name, severity, condition, summary,
                fired_at, observation_id, labels, incident_id, first_seen_at,
                last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                alert["alert_id"],
                alert["status"],
                alert["service_name"],
                alert["severity"],
                alert["condition"],
                alert["summary"],
                fired_at,
                alert.get("observation_id"),
                _json_text(alert.get("labels") or {}),
                incident_id,
                now_text,
                now_text,
            ),
        )
        incident = self._fetch_incident(connection, incident_id)
        return {
            "action": (
                "incident_created"
                if incident_id is not None
                else "recorded_without_incident"
            ),
            "alert": self._fetch_alert(connection, alert["alert_id"]),
            "incident": incident,
            "incident_created": incident_id is not None,
            "alert_recorded": True,
            "incident_transition": (
                {"applied": False, "reason": "alert_status_resolved_on_first_delivery"}
                if incident_id is None
                else {"applied": False, "reason": "incident_created_open"}
            ),
            "event": (
                None
                if incident_id is None
                else self._fetch_event(connection, incident_id, 1)
            ),
        }

    def _redeliver_alert(
        self,
        connection: sqlite3.Connection,
        *,
        existing: sqlite3.Row,
        alert: Mapping[str, Any],
        fired_at: str,
        now_text: str,
        incident_id_factory,
    ) -> dict[str, Any]:
        stored = _alert_row_to_dict(existing)
        conflicts: list[str] = []
        for column in ALERT_IDENTITY_COLUMNS:
            if column == "observation_id":
                continue
            incoming = fired_at if column == "fired_at" else alert[column]
            recorded = format_utc(stored[column]) if column == "fired_at" else stored[column]
            if incoming != recorded:
                conflicts.append(column)
        incoming_reference = alert.get("observation_id")
        if (
            incoming_reference is not None
            and stored["observation_id"] is not None
            and incoming_reference != stored["observation_id"]
        ):
            conflicts.append("observation_id")
        if conflicts:
            raise AlertIdentityConflict(
                f"alert_id {alert['alert_id']!r} was already recorded with a "
                f"different {', '.join(sorted(conflicts))}"
            )

        connection.execute(
            """
            UPDATE alerts
               SET severity = ?, summary = ?, labels = ?, observation_id = ?,
                   status = ?, last_seen_at = ?
             WHERE alert_id = ?
            """,
            (
                alert["severity"],
                alert["summary"],
                _json_text(alert.get("labels") or {}),
                incoming_reference or stored["observation_id"],
                alert["status"],
                now_text,
                alert["alert_id"],
            ),
        )
        incident_id = stored["incident_id"]
        incident = (
            None if incident_id is None else self._fetch_incident(connection, incident_id)
        )
        action = "incident_updated"
        event = None
        transition: dict[str, Any]
        if alert["status"] == "firing" and _is_terminal(incident):
            # A terminal incident is never reopened behind the state machine: the
            # alert row is updated and the refusal is reported explicitly.
            transition = {
                "applied": False,
                "reason": "incident_already_resolved",
                "incident_status": incident["status"],
            }
            action = "incident_already_resolved"
        elif incident_id is None and alert["status"] == "firing":
            # A firing alert always links to an incident: if the identifier was
            # first seen as resolved, the incident is opened on this delivery.
            incident_id = self._open_incident_for_alert(
                connection,
                alert=alert,
                now_text=now_text,
                incident_id_factory=incident_id_factory,
            )
            connection.execute(
                "UPDATE alerts SET incident_id = ? WHERE alert_id = ?",
                (incident_id, alert["alert_id"]),
            )
            event = self._fetch_event(connection, incident_id, 1)
            transition = {"applied": False, "reason": "incident_created_open"}
            action = "incident_created"
        elif incident_id is None:
            transition = {"applied": False, "reason": "alert_has_no_incident"}
            action = "recorded_without_incident"
        else:
            if alert["status"] != "resolved":
                connection.execute(
                    """
                    UPDATE incidents
                       SET last_seen_at = ?, updated_at = ?
                     WHERE incident_id = ?
                    """,
                    (now_text, now_text, incident_id),
                )
                action = "repeat_firing_refreshed_last_seen"
                transition = {"applied": False, "reason": "repeat_firing_refreshed_last_seen"}
            elif incident["status"] in TERMINAL_STATUSES:
                transition = {"applied": False, "reason": "already_resolved"}
                action = "already_resolved"
            elif not can_transition(incident["status"], "RESOLVED"):
                transition = {
                    "applied": False,
                    "reason": "transition_not_permitted",
                    "from": incident["status"],
                    "to": "RESOLVED",
                }
                action = "transition_not_permitted"
            else:
                apply_result = self._apply_transition(
                    connection,
                    incident=incident,
                    target_status="RESOLVED",
                    actor="system",
                    reason="alert resolved",
                    now_text=now_text,
                    metadata={"alert_id": alert["alert_id"]},
                )
                event = apply_result["event"]
                transition = {
                    "applied": True,
                    "reason": "alert_resolved",
                    "from": incident["status"],
                    "to": "RESOLVED",
                }
                action = "incident_resolved"
        return {
            "action": action,
            "alert": self._fetch_alert(connection, alert["alert_id"]),
            "incident": self._fetch_incident(connection, incident_id),
            "incident_created": action == "incident_created",
            "alert_recorded": False,
            "incident_transition": transition,
            "event": event,
        }

    def get_alert(self, alert_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)
            ).fetchone()
        return None if row is None else _alert_row_to_dict(row)

    def get_incident(self, incident_id: str) -> dict[str, Any] | None:
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                return self._fetch_incident(connection, incident_id)

    def get_incident_detail(
        self, incident_id: str, *, event_limit: int = DEFAULT_EVENT_LIMIT
    ) -> dict[str, Any] | None:
        """Everything one incident-detail response needs, from one read snapshot.

        This is the single retrieval boundary for ``GET /api/v1/incidents/{id}``:
        the incident row, its events, the true event count, and the referenced
        observation identifiers are read inside one deferred transaction, so a
        concurrent transition can never be half-visible. Returns ``None`` when the
        incident does not exist.
        """
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                incident = self._fetch_incident(connection, incident_id)
                if incident is None:
                    return None
                return {
                    "incident": incident,
                    "events": self._fetch_events(
                        connection, incident_id, limit=event_limit
                    ),
                    "event_count": self._count_events(connection, incident_id),
                    "referenced_observation_ids": self._fetch_referenced_observation_ids(
                        connection, incident_id
                    ),
                }

    def get_incident_evidence(
        self,
        incident_id: str,
        *,
        before_seconds: int = DEFAULT_EVIDENCE_BEFORE_SECONDS,
        after_seconds: int = DEFAULT_EVIDENCE_AFTER_SECONDS,
        observation_limit: int = DEFAULT_EVIDENCE_LIMIT,
    ) -> dict[str, Any] | None:
        """Everything one incident-evidence snapshot needs, from one read snapshot.

        The single retrieval boundary for ``GET /api/v1/incidents/{id}/evidence``:
        the incident, its full event timeline, the trigger alert, the trigger
        observation (when one is referenced), and the bounded set of nearby
        observations for the incident's service are all read inside one deferred
        transaction, so a concurrent transition or ingestion cannot be
        half-visible. Returns ``None`` when the incident does not exist.

        The evidence window is anchored on the incident's ``first_seen_at`` and is
        always bounded: the caller validates the requested bounds against the API
        contract before calling, and the query is ordered deterministically and
        capped, so this never reads the whole telemetry table.
        """
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                incident = self._fetch_incident(connection, incident_id)
                if incident is None:
                    return None
                events = self._fetch_events(
                    connection, incident_id, limit=MAX_EVENT_LIMIT
                )
                event_count = self._count_events(connection, incident_id)
                trigger_alert = self._fetch_alert_or_none(
                    connection, incident["trigger"]["alert_id"]
                )
                anchor = incident["first_seen_at"]
                window_start = anchor - timedelta(seconds=int(before_seconds))
                window_end = anchor + timedelta(seconds=int(after_seconds))
                observations, truncated = self._fetch_observations_in_window(
                    connection,
                    service_name=incident["service_name"],
                    start=window_start,
                    end=window_end,
                    limit=int(observation_limit),
                )
                trigger_observation_id = incident["trigger"]["observation_id"]
                trigger_observation = (
                    None
                    if trigger_observation_id is None
                    else self._fetch_observation(connection, trigger_observation_id)
                )
                return {
                    "incident": incident,
                    "events": events,
                    "event_count": event_count,
                    "trigger_alert": trigger_alert,
                    "trigger_observation_id": trigger_observation_id,
                    "trigger_observation": trigger_observation,
                    "observations": observations,
                    "observations_truncated": truncated,
                    "window_start": window_start,
                    "window_end": window_end,
                    "anchor": anchor,
                }

    def list_incidents(
        self,
        *,
        service_name: str | None = None,
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        self._ensure_initialized()
        clauses: list[str] = []
        parameters: list[Any] = []
        if service_name is not None:
            clauses.append("service_name = ?")
            parameters.append(service_name)
        if status is not None:
            clauses.append("status = ?")
            parameters.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        parameters.append(int(limit))
        with self._connect() as connection:
            rows = connection.execute(
                f"""
                SELECT * FROM incidents
                {where}
                ORDER BY updated_at DESC, incident_id DESC
                LIMIT ?
                """,
                tuple(parameters),
            ).fetchall()
        return [_incident_row_to_dict(row) for row in rows]

    def count_incidents(self) -> int:
        self._ensure_initialized()
        with self._connect() as connection:
            row = connection.execute("SELECT COUNT(*) AS total FROM incidents").fetchone()
        return int(row["total"])

    def get_incident_events(
        self, incident_id: str, *, limit: int = DEFAULT_EVENT_LIMIT
    ) -> list[dict[str, Any]]:
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                return self._fetch_events(connection, incident_id, limit=limit)

    def count_incident_events(self, incident_id: str) -> int:
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                return self._count_events(connection, incident_id)

    def referenced_observation_ids(self, incident_id: str) -> list[str]:
        """Observation references reachable from the incident through its alerts."""
        self._ensure_initialized()
        with self._connect() as connection:
            with self._read(connection):
                return self._fetch_referenced_observation_ids(connection, incident_id)

    def transition_incident(
        self,
        *,
        incident_id: str,
        target_status: str,
        actor: Actor,
        reason: str | None,
        now: datetime,
    ) -> dict[str, Any]:
        """Apply one explicit lifecycle transition, or report why it is refused."""
        self._ensure_initialized()
        try:
            with self._connect() as connection:
                with self._write(connection):
                    incident = self._fetch_incident(connection, incident_id)
                    if incident is None:
                        return {"result": "not_found", "incident": None, "event": None}
                    if not can_transition(incident["status"], target_status):
                        return {
                            "result": "invalid_transition",
                            "incident": incident,
                            "event": None,
                            "status_before": incident["status"],
                            "target_status": target_status,
                        }
                    applied = self._apply_transition(
                        connection,
                        incident=incident,
                        target_status=target_status,
                        actor=actor,
                        reason=reason,
                        now_text=format_utc(now),
                        metadata={"reason": reason} if reason else {},
                    )
                    return {
                        "result": "applied",
                        "incident": applied["incident"],
                        "event": applied["event"],
                        "status_before": incident["status"],
                        "target_status": target_status,
                    }
        except sqlite3.Error as exc:
            raise StoreError(f"could not apply the transition: {exc}") from exc

    def _apply_transition(
        self,
        connection: sqlite3.Connection,
        *,
        incident: Mapping[str, Any],
        target_status: str,
        actor: str,
        reason: str | None,
        now_text: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Write the state change and its event inside the caller's transaction."""
        incident_id = incident["incident_id"]
        next_sequence = self._next_sequence(connection, incident_id)
        connection.execute(
            """
            UPDATE incidents
               SET status = ?, updated_at = ?, version = version + 1
             WHERE incident_id = ? AND version = ?
            """,
            (target_status, now_text, incident_id, incident["version"]),
        )
        connection.execute(
            """
            INSERT INTO incident_events (
                incident_id, sequence, event_type, status_before, status_after,
                actor, reason, created_at, metadata
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                incident_id,
                next_sequence,
                EVENT_STATUS_TRANSITION,
                incident["status"],
                target_status,
                actor,
                reason,
                now_text,
                _json_text(metadata or {}),
            ),
        )
        return {
            "incident": self._fetch_incident(connection, incident_id),
            "event": self._fetch_event(connection, incident_id, next_sequence),
        }

    # --- internal readers ------------------------------------------------------

    def _fetch_incident(
        self, connection: sqlite3.Connection, incident_id: str | None
    ) -> dict[str, Any] | None:
        if incident_id is None:
            return None
        row = connection.execute(
            "SELECT * FROM incidents WHERE incident_id = ?", (incident_id,)
        ).fetchone()
        return None if row is None else _incident_row_to_dict(row)

    def _fetch_alert(
        self, connection: sqlite3.Connection, alert_id: str
    ) -> dict[str, Any]:
        row = connection.execute(
            "SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)
        ).fetchone()
        return _alert_row_to_dict(row)

    def _fetch_events(
        self,
        connection: sqlite3.Connection,
        incident_id: str,
        *,
        limit: int = DEFAULT_EVENT_LIMIT,
    ) -> list[dict[str, Any]]:
        rows = connection.execute(
            """
            SELECT * FROM incident_events
             WHERE incident_id = ?
             ORDER BY sequence ASC
             LIMIT ?
            """,
            (incident_id, int(limit)),
        ).fetchall()
        return [_event_row_to_dict(row) for row in rows]

    def _fetch_alert_or_none(
        self, connection: sqlite3.Connection, alert_id: str
    ) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT * FROM alerts WHERE alert_id = ?", (alert_id,)
        ).fetchone()
        return None if row is None else _alert_row_to_dict(row)

    def _fetch_observation(
        self, connection: sqlite3.Connection, observation_id: str
    ) -> dict[str, Any] | None:
        row = connection.execute(
            "SELECT * FROM telemetry_observations WHERE observation_id = ?",
            (observation_id,),
        ).fetchone()
        return None if row is None else _observation_row_to_dict(row)

    def _fetch_observations_in_window(
        self,
        connection: sqlite3.Connection,
        *,
        service_name: str,
        start: datetime,
        end: datetime,
        limit: int,
    ) -> tuple[list[dict[str, Any]], bool]:
        """Bounded, deterministically ordered observations for one service.

        One extra row is requested so truncation is detectable and reported rather
        than silently dropping evidence. Ordering is ``observed_at`` then
        ``observation_id``, both ascending, which is stable and independent of
        insertion order.
        """
        rows = connection.execute(
            """
            SELECT * FROM telemetry_observations
             WHERE service_name = ? AND observed_at >= ? AND observed_at <= ?
             ORDER BY observed_at ASC, observation_id ASC
             LIMIT ?
            """,
            (service_name, format_utc(start), format_utc(end), int(limit) + 1),
        ).fetchall()
        truncated = len(rows) > int(limit)
        return [_observation_row_to_dict(row) for row in rows[: int(limit)]], truncated

    def _count_events(
        self, connection: sqlite3.Connection, incident_id: str
    ) -> int:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM incident_events WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()
        return int(row["total"])

    def _fetch_referenced_observation_ids(
        self, connection: sqlite3.Connection, incident_id: str
    ) -> list[str]:
        rows = connection.execute(
            """
            SELECT DISTINCT observation_id FROM alerts
             WHERE incident_id = ? AND observation_id IS NOT NULL
             ORDER BY observation_id ASC
            """,
            (incident_id,),
        ).fetchall()
        return [row["observation_id"] for row in rows]

    def _fetch_event(
        self, connection: sqlite3.Connection, incident_id: str, sequence: int
    ) -> dict[str, Any]:
        row = connection.execute(
            """
            SELECT * FROM incident_events
             WHERE incident_id = ? AND sequence = ?
            """,
            (incident_id, sequence),
        ).fetchone()
        return _event_row_to_dict(row)

    def _next_sequence(self, connection: sqlite3.Connection, incident_id: str) -> int:
        row = connection.execute(
            "SELECT COALESCE(MAX(sequence), 0) AS last FROM incident_events WHERE incident_id = ?",
            (incident_id,),
        ).fetchone()
        return int(row["last"]) + 1


def identity_columns() -> Sequence[str]:
    """Exposed for documentation and tests."""
    return ALERT_IDENTITY_COLUMNS
