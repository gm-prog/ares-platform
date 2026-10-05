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
import json
import logging
from pathlib import Path
from typing import Any

from fastapi import Depends, FastAPI, HTTPException, Query, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from services.incident_service import __version__
from services.incident_service.schemas import (
    DEFAULT_LIST_LIMIT,
    MAX_EVENT_LIMIT,
    MAX_LIST_LIMIT,
    AlertIn,
    AlertIngestOut,
    AlertStateMachineOut,
    IncidentDetail,
    IncidentList,
    IncidentOut,
    IncidentTransitionIn,
    IncidentTransitionOut,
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


class Counters:
    """Minimal in-process counters; no external metrics stack is involved."""

    def __init__(self) -> None:
        self.values: Counter[str] = Counter()

    def increment(self, name: str, amount: int = 1) -> None:
        self.values[name] += amount

    def telemetry_by_service(self) -> dict[str, int]:
        """Per-service breakdown; the observed service name is recorded as-is."""
        breakdown: dict[str, int] = {}
        for name in sorted(self.values):
            if name.startswith(TELEMETRY_BY_SERVICE_PREFIX) and self.values[name]:
                breakdown[name[len(TELEMETRY_BY_SERVICE_PREFIX):]] = self.values[name]
        return breakdown

    def snapshot(self) -> dict[str, Any]:
        return {
            "service_name": SERVICE_NAME,
            "counters": {
                name: self.values[name]
                for name in sorted(self.values)
                if self.values[name]
            },
            "telemetry_ingest_by_service": self.telemetry_by_service(),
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
    counters.increment(f"ares_incident_telemetry_ingest_by_service.{payload.service_name}")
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
        counters.increment(
            f"ares_incident_telemetry_observations_stored_by_service.{payload.service_name}"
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


__all__ = ["app", "build_store", "counters", "log_event", "SERVICE_NAME"]
