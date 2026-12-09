"""FastAPI application for the Phase 0.24 operational telemetry and incident state.

The service has one job: record what an external system reports (telemetry
observations and alerts), and hold the resulting incident state in a small,
transactional SQLite store. It does not detect anomalies, does not infer alerts
from configuration, does not read the detector's status, and never performs a
remediation action. If the detector is not ready, this service keeps working:
nothing here calls it.

Three properties are deliberate and tested:

* ingestion never depends on the detector being ready or enabled;
* incidents move only along the explicit lifecycle, everything else is a 409;
* alerts are data. A ``summary`` that reads like an instruction is stored as a
  string and is never interpreted, executed, or forwarded anywhere.
"""

from __future__ import annotations

from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import hashlib
import json
import logging
from pathlib import Path
import threading
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from services.incident_service import __version__
from services.incident_service.schemas import (
    CORRELATION_INVALID,
    CORRELATION_UNKNOWN,
    CORRELATION_VALID,
    DEFAULT_EVIDENCE_AFTER_SECONDS,
    DEFAULT_EVIDENCE_BEFORE_SECONDS,
    DEFAULT_EVIDENCE_LIMIT,
    DEFAULT_LIST_LIMIT,
    EVIDENCE_FORMAT_VERSION,
    EVIDENCE_NOT_COLLECTED,
    EVIDENCE_NOT_IMPLEMENTED,
    MAX_EVENT_LIMIT,
    MAX_EVIDENCE_LIMIT,
    MAX_EVIDENCE_WINDOW_SECONDS,
    MAX_LIST_LIMIT,
    TRIGGER_OBSERVATION_IN_WINDOW,
    TRIGGER_OBSERVATION_NOT_FOUND,
    TRIGGER_OBSERVATION_NOT_REFERENCED,
    TRIGGER_OBSERVATION_OUTSIDE_WINDOW,
    AlertIn,
    AlertIngestOut,
    AlertStateMachineOut,
    EvidenceAvailability,
    EvidenceCorrelation,
    EvidenceIncident,
    EvidenceLimitations,
    EvidenceSource,
    EvidenceTelemetry,
    EvidenceTelemetryObservation,
    EvidenceTelemetrySummary,
    EvidenceTelemetryWindow,
    EvidenceTimeline,
    EvidenceTimelineEvent,
    EvidenceTrigger,
    IncidentDetail,
    IncidentEvidenceBody,
    IncidentEvidenceSnapshot,
    IncidentList,
    IncidentOut,
    IncidentTransitionIn,
    IncidentTransitionOut,
    InvestigationReport,
    RemediationPlan,
    TelemetryObservationAccepted,
    TelemetryObservationIn,
    TelemetryObservationList,
    TelemetryObservationOut,
    transition_table,
)
from services.incident_service.store import (
    AlertIdentityConflict,
    IncidentStore,
    ObservationConflict,
    StoreError,
    UnknownObservation,
    default_db_path,
)

SERVICE_NAME = "incident-manager"
logger = logging.getLogger("ares.incident_service")


def log_event(level: int, event: str, **fields: Any) -> None:
    """Structured server-side logging: one JSON object per line, no payload echo."""
    logger.log(level, json.dumps({"event": event, **fields}, sort_keys=True))


#: Counter-name prefix keeps this service's metrics namespaced and consistent.
METRIC_PREFIX = "ares_incident_"
#: Telemetry counters are additionally broken down by the observed service name.
TELEMETRY_BY_SERVICE_PREFIX = f"{METRIC_PREFIX}telemetry_ingest_by_service."
#: Stored-observation counters also broken down by the observed service name.
OBSERVATIONS_STORED_BY_SERVICE_PREFIX = (
    f"{METRIC_PREFIX}telemetry_observations_stored_by_service."
)

#: Maximum distinct service names tracked individually in per-service metric
#: counters. Beyond this cap, additional unseen names are aggregated into one
#: stable overflow bucket. This bounds the in-process counter cardinality on
#: the unauthenticated telemetry ingestion endpoint.
MAX_TRACKED_SERVICE_NAMES = 64

#: Overflow bucket label. Reserved so a literal caller-supplied service_name
#: equal to this string is also mapped to the overflow bucket.
OVERFLOW_SERVICE_LABEL = "__other__"


class Counters:
    """Minimal in-process counters; no external metrics stack is involved.

    Per-service metric dimensions are bounded: at most ``MAX_TRACKED_SERVICE_NAMES``
    distinct service names are tracked individually for the telemetry-by-service
    and observations-stored-by-service counters. Additional unseen names are
    aggregated into the ``OVERFLOW_SERVICE_LABEL`` bucket. This is a metrics-only
    restriction: telemetry rows with overflow service names are still persisted
    normally, and global counters are unaffected.

    All counter mutations and snapshot reads are protected by a single lock to
    prevent concurrent mutation during iteration and ensure the cardinality cap
    is enforced atomically.
    """

    def __init__(self) -> None:
        self.values: Counter[str] = Counter()
        # Set of service names currently tracked in per-service metric keys.
        # Bounded to MAX_TRACKED_SERVICE_NAMES; once full, new names go to
        # the overflow bucket. Protected by _lock for thread safety.
        self._tracked_services: set[str] = set()
        self._lock = threading.Lock()

    def _resolve_service_metric_name_locked(
        self, prefix: str, service_name: str
    ) -> str:
        """Return the counter key for a per-service metric.

        Must be called with ``_lock`` held. If the service is already tracked or
        capacity remains, it gets its own key. Otherwise the overflow bucket key
        is returned. The overflow name is never added to ``_tracked_services``
        so it cannot grow unbounded. Caller-supplied names equal to
        ``OVERFLOW_SERVICE_LABEL`` are also mapped to the overflow bucket.
        """
        if service_name == OVERFLOW_SERVICE_LABEL:
            return f"{prefix}{OVERFLOW_SERVICE_LABEL}"
        if service_name in self._tracked_services:
            return f"{prefix}{service_name}"
        if len(self._tracked_services) < MAX_TRACKED_SERVICE_NAMES:
            self._tracked_services.add(service_name)
            return f"{prefix}{service_name}"
        return f"{prefix}{OVERFLOW_SERVICE_LABEL}"

    def increment(self, name: str, amount: int = 1) -> None:
        with self._lock:
            self.values[name] += amount

    def increment_by_service(
        self, prefix: str, service_name: str, amount: int = 1
    ) -> None:
        """Increment a per-service metric counter with bounded cardinality.

        The name resolution and counter increment are atomic: the lock is held
        for the entire operation so concurrent calls cannot violate the cap or
        lose counts.
        """
        with self._lock:
            key = self._resolve_service_metric_name_locked(prefix, service_name)
            self.values[key] += amount

    def telemetry_by_service(self) -> dict[str, int]:
        """Per-service breakdown; overflow names are aggregated under the
        overflow label rather than individually enumerated."""
        breakdown: dict[str, int] = {}
        for name in sorted(self.values):
            if name.startswith(TELEMETRY_BY_SERVICE_PREFIX) and self.values[name]:
                breakdown[name[len(TELEMETRY_BY_SERVICE_PREFIX):]] = self.values[name]
        return breakdown

    def observations_stored_by_service(self) -> dict[str, int]:
        """Per-service stored-observation breakdown with bounded cardinality."""
        breakdown: dict[str, int] = {}
        for name in sorted(self.values):
            if name.startswith(OBSERVATIONS_STORED_BY_SERVICE_PREFIX) and self.values[name]:
                breakdown[name[len(OBSERVATIONS_STORED_BY_SERVICE_PREFIX):]] = self.values[name]
        return breakdown

    def snapshot(self) -> dict[str, Any]:
        """Return a consistent snapshot of all counters.

        The lock is held during iteration so a snapshot cannot observe a
        partially-mutated counter dictionary.
        """
        with self._lock:
            return {
                "service_name": SERVICE_NAME,
                "counters": {
                    name: self.values[name]
                    for name in sorted(self.values)
                    if self.values[name]
                },
                "telemetry_ingest_by_service": self.telemetry_by_service(),
                "observations_stored_by_service": self.observations_stored_by_service(),
            }


counters = Counters()


def build_store(db_path: str | Path | None = None) -> IncidentStore:
    """Create the store used by the process; tests override this dependency."""
    return IncidentStore(db_path)


def get_store(request: Request) -> IncidentStore:
    """Return the process-wide store (FastAPI dependency, overridable in tests)."""
    store = getattr(request.app.state, "store", None)
    if store is None:  # pragma: no cover - only when startup failed hard
        store = build_store()
        request.app.state.store = store
    return store


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = build_store()
    app.state.store = store
    app.state.store_path = Path(getattr(store, "db_path", default_db_path()))
    try:
        store.initialize()
    except StoreError as exc:
        # Keep serving so /healthz can report the failure; never crash-loop.
        log_event(logging.ERROR, "store_initialization_failed", detail=str(exc))
    log_event(logging.INFO, "service_started", service=SERVICE_NAME)
    yield
    log_event(logging.INFO, "service_stopped", service=SERVICE_NAME)


app = FastAPI(
    title="ARES incident manager (Phase 0.24)",
    version=__version__,
    summary=(
        "Operational telemetry ingestion and persistent incident state. "
        "Alerts are external input; nothing here is autonomous."
    ),
    lifespan=lifespan,
)


def _sanitized_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validation detail without echoing submitted values back to the caller."""
    sanitized = []
    for error in errors:
        item = {
            "location": list(error.get("loc", ())),
            "message": error.get("msg", "invalid value"),
            "type": error.get("type", "value_error"),
        }
        context = error.get("ctx")
        if isinstance(context, dict):
            safe_context = {
                key: value
                for key, value in context.items()
                if isinstance(value, (str, int, float, bool)) and key != "error"
            } or {
                key: str(value)
                for key, value in context.items()
                if key in {"limit", "ge", "le", "max_length", "min_length"}
            }
            item["context"] = safe_context
        sanitized.append(item)
    return sanitized


@app.exception_handler(RequestValidationError)
async def validation_error_handler(
    request: Request, exc: RequestValidationError
) -> JSONResponse:
    """Malformed payloads and query parameters are client errors: 400, not 500."""
    log_event(
        logging.WARNING,
        "request_validation_failed",
        path=request.url.path,
        errors=len(exc.errors()),
    )
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "detail": "request validation failed",
            "errors": _sanitized_errors(exc.errors()),
        },
    )


@app.exception_handler(HTTPException)
async def http_error_handler(request: Request, exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {"detail": exc.detail}
    return JSONResponse(status_code=exc.status_code, content=detail, headers=exc.headers)


@app.exception_handler(StoreError)
async def store_error_handler(request: Request, exc: StoreError) -> JSONResponse:
    """Persistence failures are visible: 500 plus a structured server-side log."""
    log_event(
        logging.ERROR,
        "store_failure",
        path=request.url.path,
        error_type=type(exc).__name__,
        detail=str(exc),
    )
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "operational store failure", "error_type": type(exc).__name__},
    )


@app.get("/healthz", tags=["health"])
def healthz(store: IncidentStore = Depends(get_store)) -> JSONResponse:
    """200 only when the process serves requests and the SQLite store is usable.

    The body reports no filesystem paths and no configuration values.
    """
    if store.usable():
        return JSONResponse(status_code=status.HTTP_200_OK, content={"status": "healthy", "service": SERVICE_NAME, "database": "ok"})
    log_event(logging.ERROR, "health_check_failed", database="unavailable")
    return JSONResponse(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        content={"status": "unhealthy", "service": SERVICE_NAME, "database": "unavailable"},
    )


@app.get("/metrics", tags=["operations"])
def metrics() -> dict[str, Any]:
    """Minimal counters for this service only; no external metrics backend."""
    return counters.snapshot()


@app.get("/api/v1/incidents/state-machine", response_model=AlertStateMachineOut, tags=["incidents"])
def incidents_state_machine() -> AlertStateMachineOut:
    """The complete, explicit lifecycle; anything not listed is refused."""
    return AlertStateMachineOut(
        allowed_transitions=transition_table(), terminal_statuses=["RESOLVED"]
    )


# --- telemetry -----------------------------------------------------------------


@app.post(
    "/api/v1/telemetry/observations",
    response_model=TelemetryObservationAccepted,
    status_code=status.HTTP_201_CREATED,
    tags=["telemetry"],
)
def post_observation(
    payload: TelemetryObservationIn,
    response: Response,
    store: IncidentStore = Depends(get_store),
) -> TelemetryObservationAccepted:
    """Store one operational observation; detector state is irrelevant here.

    Only operational measurements are accepted. Experimental evidence fields
    (``experiment_phase``, ``fault_latency_ms``, ``fault_error_rate_pct``,
    ``cpu_usage_pct``, ``packet_loss_pct``, ``detector_result``,
    ``detector_skip_reason``) are unknown fields and are rejected.
    """
    counters.increment("ares_incident_telemetry_ingest_attempts_total")
    counters.increment_by_service(TELEMETRY_BY_SERVICE_PREFIX, payload.service_name)
    try:
        row, created = store.insert_observation(
            payload.model_dump() | {"received_at": datetime.now(timezone.utc)}
        )
    except ObservationConflict as exc:
        counters.increment("ares_incident_telemetry_ingest_failures_total")
        counters.increment("ares_incident_telemetry_observation_conflicts_total")
        log_event(
            logging.WARNING,
            "observation_conflict",
            service_name=payload.service_name,
            detail=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": "observation_id already exists with different measurements",
                "observation_id": payload.observation_id,
            },
        ) from exc
    except StoreError:
        counters.increment("ares_incident_telemetry_ingest_failures_total")
        raise
    if not created:
        response.status_code = status.HTTP_200_OK
        counters.increment("ares_incident_telemetry_observation_redeliveries_total")
    else:
        counters.increment("ares_incident_telemetry_observations_stored_total")
        counters.increment_by_service(
            OBSERVATIONS_STORED_BY_SERVICE_PREFIX, payload.service_name
        )
    return TelemetryObservationAccepted(
        status="created" if created else "already_recorded",
        observation=TelemetryObservationOut(**row),
    )


@app.get(
    "/api/v1/telemetry/observations",
    response_model=TelemetryObservationList,
    tags=["telemetry"],
)
def list_observations(
    service_name: str | None = Query(default=None, min_length=1, max_length=100),
    since: datetime | None = Query(default=None),
    limit: int = Query(default=DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> TelemetryObservationList:
    """Newest-first operational observations, bounded and free of internal paths."""
    if since is not None and (since.tzinfo is None or since.utcoffset() is None):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"detail": "since must include a timezone offset"},
        )
    rows = store.list_observations(service_name=service_name, since=since, limit=limit)
    return TelemetryObservationList(
        observations=[TelemetryObservationOut(**row) for row in rows],
        count=len(rows),
        limit=limit,
    )


@app.get(
    "/api/v1/telemetry/observations/{observation_id}",
    response_model=TelemetryObservationOut,
    tags=["telemetry"],
)
def get_observation(
    observation_id: str, store: IncidentStore = Depends(get_store)
) -> TelemetryObservationOut:
    row = store.get_observation(observation_id)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown observation_id", "observation_id": observation_id},
        )
    return TelemetryObservationOut(**row)


# --- alerts --------------------------------------------------------------------


@app.post(
    "/api/v1/alerts",
    response_model=AlertIngestOut,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {
            "model": AlertIngestOut,
            "description": (
                "Idempotent redelivery of an already-recorded alert_id: no new "
                "alert resource was created (alert_recorded is false)."
            ),
        }
    },
    tags=["alerts"],
)
def post_alert(
    payload: AlertIn, response: Response, store: IncidentStore = Depends(get_store)
) -> AlertIngestOut:
    """Record an external alert and apply only lifecycle-permitted transitions.

    A firing alert opens exactly one incident per ``alert_id``; redeliveries are
    idempotent and may refresh ``last_seen_at``. A resolved alert resolves the
    linked incident only where the lifecycle permits it: resolving an ``OPEN``
    incident is reported as ``transition_not_permitted`` and changes no state.

    Status semantics: ``201 Created`` only when this request created a new alert
    row. An identical redelivery creates nothing and returns ``200 OK`` with
    ``alert_recorded`` false, even when that delivery is what first opens the
    incident; the body still reports ``incident_created``. Conflicting reuse of an
    ``alert_id`` remains ``409``.
    """
    counters.increment("ares_incident_alerts_received_total")
    counters.increment(f"ares_incident_alerts_received_by_severity.{payload.severity}")
    try:
        outcome = store.ingest_alert(
            alert=payload.model_dump(), now=datetime.now(timezone.utc)
        )
    except UnknownObservation as exc:
        counters.increment("ares_incident_alert_rejections_total")
        log_event(
            logging.WARNING,
            "alert_rejected_unknown_observation",
            observation_id=payload.observation_id,
        )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={
                "detail": "alert references an observation that is not stored",
                "observation_id": payload.observation_id,
                "note": str(exc),
            },
        ) from exc
    except AlertIdentityConflict as exc:
        counters.increment("ares_incident_alert_rejections_total")
        counters.increment("ares_incident_alert_identity_conflicts_total")
        log_event(
            logging.WARNING, "alert_identity_conflict", detail=str(exc)
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": "alert_id was already recorded with an incompatible identity",
                "alert_id": payload.alert_id,
                "conflicting_fields": str(exc),
            },
        ) from exc
    except StoreError:
        counters.increment("ares_incident_alert_rejections_total")
        raise
    if not outcome["alert_recorded"]:
        # Idempotent redelivery: no new alert resource, so not a 201.
        response.status_code = status.HTTP_200_OK
    if outcome["action"] == "incident_created":
        counters.increment("ares_incident_incidents_created_total")
    if outcome["action"] == "incident_resolved":
        counters.increment("ares_incident_transitions_total")
        counters.increment("ares_incident_transitions_system_total")
    if outcome["action"] == "transition_not_permitted":
        counters.increment("ares_incident_invalid_transitions_total")
    return AlertIngestOut(
        alert=outcome["alert"],
        incident=outcome["incident"],
        incident_created=outcome["incident_created"],
        incident_transition=outcome["incident_transition"],
        alert_recorded=outcome.get("alert_recorded", True),
        event=outcome.get("event"),
    )


# --- incidents -----------------------------------------------------------------


@app.get("/api/v1/incidents", response_model=IncidentList, tags=["incidents"])
def list_incidents(
    service_name: str | None = Query(default=None, min_length=1, max_length=100),
    status_filter: str | None = Query(default=None, alias="status"),
    limit: int = Query(default=DEFAULT_LIST_LIMIT, ge=1, le=MAX_LIST_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> IncidentList:
    """Incidents ordered by most recent update; references only, no payload copies."""
    allowed_statuses = {"OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED"}
    if status_filter is not None and status_filter not in allowed_statuses:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={
                "detail": "unknown status filter",
                "allowed": sorted(allowed_statuses),
            },
        )
    rows = store.list_incidents(
        service_name=service_name, status=status_filter, limit=limit
    )
    return IncidentList(
        incidents=[IncidentOut(**row) for row in rows], count=len(rows), limit=limit
    )


@app.get(
    "/api/v1/incidents/{incident_id}",
    response_model=IncidentDetail,
    tags=["incidents"],
)
def get_incident(
    incident_id: str,
    event_limit: int = Query(default=50, ge=1, le=MAX_EVENT_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> IncidentDetail:
    """Incident metadata, lifecycle history, and referenced observation ids.

    The whole response comes from one store read snapshot
    (``IncidentStore.get_incident_detail``) rather than from four independent
    queries, so a concurrent transition can never produce a response that mixes
    versions or half-sees an event.
    """
    detail = store.get_incident_detail(incident_id, event_limit=event_limit)
    if detail is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown incident_id", "incident_id": incident_id},
        )
    return IncidentDetail(
        **detail["incident"],
        events=detail["events"],
        event_count=detail["event_count"],
        referenced_observation_ids=detail["referenced_observation_ids"],
    )


@app.post(
    "/api/v1/incidents/{incident_id}/transitions",
    response_model=IncidentTransitionOut,
    tags=["incidents"],
)
def transition_incident(
    incident_id: str,
    payload: IncidentTransitionIn,
    store: IncidentStore = Depends(get_store),
) -> IncidentTransitionOut:
    """Apply one explicit lifecycle transition; invalid transitions are 409."""
    result = store.transition_incident(
        incident_id=incident_id,
        target_status=payload.target_status,
        actor=payload.actor,
        reason=payload.reason,
        now=datetime.now(timezone.utc),
    )
    if result["result"] == "not_found":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown incident_id", "incident_id": incident_id},
        )
    if result["result"] == "invalid_transition":
        counters.increment("ares_incident_invalid_transitions_total")
        log_event(
            logging.WARNING,
            "invalid_transition_refused",
            incident_id=incident_id,
            status_before=result["status_before"],
            target_status=result["target_status"],
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "detail": "transition not permitted by the incident lifecycle",
                "incident_id": incident_id,
                "status_before": result["status_before"],
                "target_status": result["target_status"],
                "allowed_transitions": transition_table(),
            },
        )
    counters.increment("ares_incident_transitions_total")
    counters.increment(f"{METRIC_PREFIX}transitions_{payload.actor}_total")
    return IncidentTransitionOut(incident=result["incident"], event=result["event"])


# --- evidence assembly (Phase 0.25) ---------------------------------------------

#: The only operational telemetry fields an evidence observation may carry. This
#: is an explicit allow-list: internal storage columns (for example `received_at`)
#: and every experimental/evidence field of the Phase 0.15-0.23 pipelines are
#: structurally excluded from the evidence contract.
_EVIDENCE_OBSERVATION_FIELDS = (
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
)


#: The only incident fields the evidence snapshot exposes. The Phase 0.24 detail
#: shape embeds a nested trigger dict; the evidence contract states the incident
#: and its trigger separately, so the projection is explicit rather than implied.
_EVIDENCE_INCIDENT_FIELDS = (
    "incident_id",
    "service_name",
    "severity",
    "status",
    "first_seen_at",
    "last_seen_at",
    "created_at",
    "updated_at",
    "version",
)


def evidence_observation(row: dict[str, Any]) -> EvidenceTelemetryObservation:
    """Project one stored observation onto the evidence contract."""
    return EvidenceTelemetryObservation(
        **{field: row[field] for field in _EVIDENCE_OBSERVATION_FIELDS}
    )


def evidence_incident(row: dict[str, Any]) -> EvidenceIncident:
    """Project one stored incident onto the evidence contract."""
    return EvidenceIncident(**{field: row[field] for field in _EVIDENCE_INCIDENT_FIELDS})


#: Evidence sources this phase does not collect or implement, reported honestly.
_NOT_COLLECTED_SOURCES = ("logs", "traces")
_NOT_IMPLEMENTED_SOURCES = ("service_topology", "deployment_history", "runbooks")

#: Documented canonical serialization for the evidence integrity hash.
EVIDENCE_HASH_ALGORITHM = "sha256"
EVIDENCE_CANONICAL_SERIALIZATION = (
    "JSON with sorted keys, UTF-8 encoding, UTF-8 characters preserved, "
    "compact separators and no insignificant whitespace"
)


def canonical_evidence_json(body: dict[str, Any]) -> str:
    """Canonical serialization of an evidence body, excluding any hash field.

    Whitespace, key order, and non-ASCII escaping cannot change the result, so two
    semantically identical snapshots always serialize identically.
    """
    content = {key: value for key, value in body.items() if key != "evidence_sha256"}
    return json.dumps(
        content, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def evidence_sha256(body: dict[str, Any]) -> str:
    """Deterministic integrity identifier over the canonical evidence content."""
    return hashlib.sha256(canonical_evidence_json(body).encode("utf-8")).hexdigest()


def _telemetry_summary(observation_dicts: list[dict[str, Any]]) -> EvidenceTelemetrySummary:
    """Descriptive arithmetic over the selected observations; never inference."""
    if not observation_dicts:
        return EvidenceTelemetrySummary(
            observation_count=0, total_requests=0, total_errors=0
        )
    error_rates = [row["error_rate_pct"] for row in observation_dicts]
    latencies = [row["avg_latency_ms"] for row in observation_dicts]
    count = len(observation_dicts)
    return EvidenceTelemetrySummary(
        observation_count=count,
        total_requests=sum(row["request_count"] for row in observation_dicts),
        total_errors=sum(row["error_count"] for row in observation_dicts),
        min_error_rate_pct=round(min(error_rates), 6),
        max_error_rate_pct=round(max(error_rates), 6),
        mean_error_rate_pct=round(sum(error_rates) / count, 6),
        min_avg_latency_ms=round(min(latencies), 6),
        max_avg_latency_ms=round(max(latencies), 6),
        mean_avg_latency_ms=round(sum(latencies) / count, 6),
    )


def _build_correlation(
    *,
    incident: dict[str, Any],
    trigger_alert: dict[str, Any] | None,
    trigger_observation_id: str | None,
    trigger_observation: dict[str, Any] | None,
    trigger_observation_in_window: bool,
    observation_count: int,
) -> EvidenceCorrelation:
    """Evaluate the stored linkage between incident, alert, and observation.

    Nothing is repaired and nothing is inferred: a check that cannot be evaluated
    is reported as ``unknown``, a check that fails is reported as ``invalid``, and
    the raw mismatch is quoted in ``details`` so the inconsistency is auditable.
    """
    details: list[str] = []
    incident_service = incident["service_name"]
    checks: list[bool | str] = []

    if trigger_alert is None:
        service_check: bool | str = "unknown"
        details.append(
            "trigger alert "
            f"{incident['trigger']['alert_id']!r} is not present in stored alerts"
        )
    else:
        service_check = incident_service == trigger_alert["service_name"]
        if not service_check:
            details.append(
                f"incident service_name={incident_service!r} does not match "
                f"alert service_name={trigger_alert['service_name']!r}"
            )
    checks.append(service_check)

    if trigger_observation_id is None:
        observation_check: bool | str = "unknown"
        details.append("trigger alert references no observation")
    elif trigger_observation is None:
        observation_check = "unknown"
        details.append(
            f"referenced observation {trigger_observation_id!r} is not stored"
        )
    else:
        observation_check = trigger_observation["service_name"] == incident_service
        if not observation_check:
            details.append(
                f"referenced observation service_name="
                f"{trigger_observation['service_name']!r} does not match incident "
                f"service_name={incident_service!r}"
            )
    checks.append(observation_check)

    if any(check is False for check in checks):
        status = CORRELATION_INVALID
    elif trigger_observation_id is not None and observation_check == "unknown":
        # A referenced observation that cannot be resolved leaves the linkage
        # unproven, which is not the same as valid.
        status = CORRELATION_UNKNOWN
    elif service_check == "unknown":
        status = CORRELATION_UNKNOWN
    else:
        status = CORRELATION_VALID

    if trigger_observation_id is None:
        state = TRIGGER_OBSERVATION_NOT_REFERENCED
    elif trigger_observation is None:
        state = TRIGGER_OBSERVATION_NOT_FOUND
    elif trigger_observation_in_window:
        state = TRIGGER_OBSERVATION_IN_WINDOW
    else:
        state = TRIGGER_OBSERVATION_OUTSIDE_WINDOW

    return EvidenceCorrelation(
        incident_service_matches_trigger=service_check,
        trigger_observation_matches_incident_service=observation_check,
        observation_count=observation_count,
        trigger_observation_present=trigger_observation is not None,
        trigger_observation_in_window=trigger_observation_in_window,
        trigger_observation_state=state,
        status=status,
        valid_for_investigation=status == CORRELATION_VALID,
        details=details,
    )


def _build_availability(
    *,
    trigger_alert: dict[str, Any] | None,
    event_count: int,
    observation_count: int,
) -> EvidenceAvailability:
    """Report what evidence ARES actually has, and why anything else is absent."""
    return EvidenceAvailability(
        metrics=EvidenceSource(
            available=True,
            reason=(
                None
                if observation_count
                else "no observations within requested evidence window"
            ),
            count=observation_count,
        ),
        incident_events=EvidenceSource(available=event_count > 0, count=event_count),
        alerts=EvidenceSource(
            available=trigger_alert is not None,
            reason=None if trigger_alert is not None else "trigger_alert_not_found",
            count=None if trigger_alert is None else 1,
        ),
        logs=EvidenceSource(available=False, reason=EVIDENCE_NOT_COLLECTED),
        traces=EvidenceSource(available=False, reason=EVIDENCE_NOT_COLLECTED),
        service_topology=EvidenceSource(available=False, reason=EVIDENCE_NOT_IMPLEMENTED),
        deployment_history=EvidenceSource(
            available=False, reason=EVIDENCE_NOT_IMPLEMENTED
        ),
        runbooks=EvidenceSource(available=False, reason=EVIDENCE_NOT_IMPLEMENTED),
    )


def build_evidence_snapshot(
    bundle: dict[str, Any],
    *,
    before_seconds: int,
    after_seconds: int,
    observation_limit: int,
) -> IncidentEvidenceSnapshot:
    """Assemble the canonical evidence document from one coherent store read.

    Pure and deterministic: the same store bundle and the same query parameters
    always produce the same document and the same ``evidence_sha256``. No wall
    clock value, request identifier, or random value is included.
    """
    incident = bundle["incident"]
    trigger_alert = bundle["trigger_alert"]
    trigger_observation = bundle["trigger_observation"]
    observations = bundle["observations"]
    window_start = bundle["window_start"]
    window_end = bundle["window_end"]

    observation_models = [evidence_observation(row) for row in observations]
    # Temporal membership belongs to the referenced observation itself. It is
    # decided from its own timestamp against the declared window, both endpoints
    # inclusive, and never from membership of the service-filtered telemetry
    # selection: a cross-service observation, or one dropped by the requested
    # limit, is still inside the window when its timestamp says so.
    trigger_observation_in_window = (
        trigger_observation is not None
        and window_start <= trigger_observation["observed_at"] <= window_end
    )
    event_models = [
        EvidenceTimelineEvent(
            sequence=event["sequence"],
            event_type=event["event_type"],
            status_before=event["status_before"],
            status_after=event["status_after"],
            actor=event["actor"],
            reason=event["reason"],
            created_at=event["created_at"],
        )
        for event in bundle["events"]
    ]
    timeline_truncated = bundle["event_count"] > len(event_models)

    timeline = EvidenceTimeline(
        events=event_models,
        event_count=bundle["event_count"],
        truncated=timeline_truncated,
    )
    correlation = _build_correlation(
        incident=incident,
        trigger_alert=trigger_alert,
        trigger_observation_id=bundle["trigger_observation_id"],
        trigger_observation=trigger_observation,
        trigger_observation_in_window=trigger_observation_in_window,
        observation_count=len(observation_models),
    )
    telemetry = EvidenceTelemetry(
        window=EvidenceTelemetryWindow(
            anchor="incident.first_seen_at",
            before_seconds=int(before_seconds),
            after_seconds=int(after_seconds),
            window_start=window_start,
            window_end=window_end,
        ),
        observations=observation_models,
        observation_count=len(observation_models),
        limit=int(observation_limit),
        truncated=bundle["observations_truncated"],
        summary=_telemetry_summary(observations),
        trigger_observation=(
            None
            if trigger_observation is None
            else evidence_observation(trigger_observation)
        ),
    )
    availability = _build_availability(
        trigger_alert=trigger_alert,
        event_count=bundle["event_count"],
        observation_count=len(observation_models),
    )

    notes = [
        "evidence is assembled read-only; no root cause is determined and no "
        "remediation is proposed",
        "telemetry evidence is bounded to stored operational observations for the "
        "incident's service within the declared window",
        "logs, traces, service topology, deployment history, and runbooks are not "
        "collected by this phase and are never fabricated",
        "missing telemetry means no matching observation was stored; it is not a "
        "statement that the service was healthy",
    ]
    if telemetry.truncated:
        notes.append(
            f"telemetry evidence was truncated at the requested limit of "
            f"{int(observation_limit)} observations"
        )
    if timeline_truncated:
        notes.append("incident timeline was truncated at the platform event bound")
    if correlation.status == CORRELATION_INVALID:
        notes.append(
            "stored correlation is internally inconsistent; the records are "
            "reported as-is and were not repaired"
        )
    if correlation.status == CORRELATION_UNKNOWN:
        notes.append("stored correlation could not be fully evaluated")

    body = IncidentEvidenceBody(
        evidence_format_version=EVIDENCE_FORMAT_VERSION,
        incident=evidence_incident(incident),
        trigger=EvidenceTrigger(
            alert_id=incident["trigger"]["alert_id"],
            alert_status=None if trigger_alert is None else trigger_alert["status"],
            condition=(
                incident["trigger"]["condition"]
                if trigger_alert is None
                else trigger_alert["condition"]
            ),
            summary=(
                incident["trigger"]["summary"]
                if trigger_alert is None
                else trigger_alert["summary"]
            ),
            severity=None if trigger_alert is None else trigger_alert["severity"],
            fired_at=None if trigger_alert is None else trigger_alert["fired_at"],
            observation_id=bundle["trigger_observation_id"],
        ),
        timeline=timeline,
        telemetry=telemetry,
        correlation=correlation,
        availability=availability,
        limitations=EvidenceLimitations(
            notes=notes,
            not_collected=[*_NOT_COLLECTED_SOURCES, *_NOT_IMPLEMENTED_SOURCES],
            telemetry_truncated=telemetry.truncated,
            timeline_truncated=timeline_truncated,
        ),
    )
    return IncidentEvidenceSnapshot(
        **body.model_dump(), evidence_sha256=evidence_sha256(body.model_dump(mode="json"))
    )


@app.get(
    "/api/v1/incidents/{incident_id}/evidence",
    response_model=IncidentEvidenceSnapshot,
    tags=["incidents"],
)
def get_incident_evidence(
    incident_id: str,
    before_seconds: int = Query(default=DEFAULT_EVIDENCE_BEFORE_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    after_seconds: int = Query(default=DEFAULT_EVIDENCE_AFTER_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    limit: int = Query(default=DEFAULT_EVIDENCE_LIMIT, ge=1, le=MAX_EVIDENCE_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> IncidentEvidenceSnapshot:
    """Read-only incident evidence snapshot: what evidence actually existed.

    The response answers what the incident is, which alert triggered it, what
    operational telemetry was stored around it, what lifecycle transitions
    happened, how the pieces correlate, and which evidence sources are simply not
    available. It performs no model inference, no state change, and no diagnosis,
    and it never fabricates logs, traces, topology, deployment history, or
    runbooks. Out-of-range window or limit values are rejected (400) rather than
    silently clamped.
    """
    bundle = store.get_incident_evidence(
        incident_id,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )
    if bundle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown incident_id", "incident_id": incident_id},
        )
    counters.increment("ares_incident_evidence_reads_total")
    return build_evidence_snapshot(
        bundle,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )


@app.get(
    "/api/v1/incidents/{incident_id}/investigation",
    response_model=InvestigationReport,
    tags=["incidents"],
)
def get_incident_investigation(
    incident_id: str,
    before_seconds: int = Query(default=DEFAULT_EVIDENCE_BEFORE_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    after_seconds: int = Query(default=DEFAULT_EVIDENCE_AFTER_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    limit: int = Query(default=DEFAULT_EVIDENCE_LIMIT, ge=1, le=MAX_EVIDENCE_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> InvestigationReport:
    """Read-only investigation report: evidence-bounded patterns and hypotheses.

    The report consumes one exact Phase 0.25 evidence snapshot and produces
    deterministic, evidence-bounded findings. It distinguishes facts, patterns,
    hypotheses, gaps, and unknowns. It never promotes correlation to causation,
    recommends remediation, or fabricates unavailable evidence.

    The response includes:
    - Error-rate and latency patterns around the alert anchor
    - Joint metric patterns
    - Data sufficiency assessment
    - Explicit evidence gaps (including unavailable modalities)
    - Limitations and scope statements

    The investigation is bound to one exact evidence snapshot via evidence_sha256.
    The investigation_sha256 field provides deterministic output hashing.

    Out-of-range window or limit values are rejected (400) rather than silently
    clamped. Unknown incidents return 404.
    """
    from .investigation import UnsupportedEvidenceFormatVersion, investigate

    bundle = store.get_incident_evidence(
        incident_id,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )
    if bundle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown incident_id", "incident_id": incident_id},
        )
    counters.increment("ares_incident_investigation_reads_total")

    # Build the evidence snapshot from the same bundle
    snapshot = build_evidence_snapshot(
        bundle,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )

    # Run the investigation engine on the exact snapshot. An unsupported
    # internal evidence format is an internal-contract failure, not a
    # successful investigation: fail closed with a generic 500 (same shape
    # family as StoreError handling) and never leak internals.
    try:
        return investigate(snapshot)
    except UnsupportedEvidenceFormatVersion as exc:
        log_event(
            logging.ERROR,
            "investigation_unsupported_evidence_version",
            incident_id=incident_id,
            detail=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "detail": "investigation unavailable",
                "error_type": type(exc).__name__,
            },
        ) from exc




@app.get(
    "/api/v1/incidents/{incident_id}/remediation-plan",
    response_model=RemediationPlan,
    tags=["incidents"],
)
def get_incident_remediation_plan(
    incident_id: str,
    before_seconds: int = Query(default=DEFAULT_EVIDENCE_BEFORE_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    after_seconds: int = Query(default=DEFAULT_EVIDENCE_AFTER_SECONDS, ge=0, le=MAX_EVIDENCE_WINDOW_SECONDS),
    limit: int = Query(default=DEFAULT_EVIDENCE_LIMIT, ge=1, le=MAX_EVIDENCE_LIMIT),
    store: IncidentStore = Depends(get_store),
) -> RemediationPlan:
    """Read-only, bounded remediation plan; no action is selected or executed.

    The route performs exactly one coherent evidence-store read, runs the
    existing Phase 0.26 investigation over that snapshot, and converts the
    validated report into manual evidence-gathering and human-review steps.
    The planner never authorizes service, incident, deployment, or data changes.
    """
    from .investigation import UnsupportedEvidenceFormatVersion, investigate
    from .remediation_planning import (
        InvalidInvestigationReport,
        UnsupportedEvidenceFormatVersionForPlanning,
        UnsupportedInvestigationFormatVersion,
        plan_remediation,
    )

    bundle = store.get_incident_evidence(
        incident_id,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )
    if bundle is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"detail": "unknown incident_id", "incident_id": incident_id},
        )
    counters.increment("ares_incident_remediation_plan_reads_total")

    snapshot = build_evidence_snapshot(
        bundle,
        before_seconds=before_seconds,
        after_seconds=after_seconds,
        observation_limit=limit,
    )
    try:
        investigation = investigate(snapshot)
        return plan_remediation(investigation)
    except (
        UnsupportedEvidenceFormatVersion,
        UnsupportedEvidenceFormatVersionForPlanning,
        UnsupportedInvestigationFormatVersion,
        InvalidInvestigationReport,
    ) as exc:
        log_event(
            logging.ERROR,
            "remediation_plan_internal_contract_failed",
            incident_id=incident_id,
            detail=str(exc),
        )
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail={
                "detail": "remediation planning unavailable",
                "error_type": type(exc).__name__,
            },
        ) from exc


__all__ = ["app", "build_store", "counters", "log_event", "SERVICE_NAME"]
