"""Phase 0.24 operational state contracts for the ARES incident service.

Three normalized payloads make up the operational boundary:

* a *telemetry observation* - what the service measured during one window;
* an *alert* - an externally supplied detection signal;
* an *incident transition* - an explicit lifecycle request.

The contracts are strict on purpose: fields are never coerced, unknown fields
are rejected, and values that a detector could not consume (NaN, infinity,
timezone-naive timestamps, out-of-range counts) never enter operational state.
Only operational fields exist here; the experimental/evidence fields of the
Phase 0.15-0.23 pipelines (``experiment_phase``, ``fault_latency_ms``,
``fault_error_rate_pct``, ``cpu_usage_pct``, ``packet_loss_pct``,
``detector_result``, ``detector_skip_reason``) are deliberately absent and are
rejected as unknown fields if supplied.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

#: Alert status values understood by this phase.
AlertStatus = Literal["firing", "resolved"]
#: Alert severities.
AlertSeverity = Literal["low", "medium", "high", "critical"]
#: Actors allowed to drive a lifecycle transition in this phase. ``agent`` is
#: deliberately absent: the operational layer is proven before an agent exists.
Actor = Literal["system", "operator"]
#: Incident lifecycle states.
IncidentStatus = Literal["OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED"]

#: Terminal states never transition onwards.
TERMINAL_STATUSES: tuple[str, ...] = ("RESOLVED",)

#: The complete, explicit lifecycle for this phase. Anything else is rejected.
ALLOWED_TRANSITIONS: tuple[tuple[str, str], ...] = (
    ("OPEN", "INVESTIGATING"),
    ("INVESTIGATING", "RESOLVED"),
    ("INVESTIGATING", "ESCALATED"),
    ("ESCALATED", "RESOLVED"),
)

#: Event types written to the append-only incident history.
EVENT_INCIDENT_CREATED = "incident_created"
EVENT_STATUS_TRANSITION = "status_transition"

#: Bounds that keep operational queries and payloads finite.
MAX_LABELS = 32
MAX_LABEL_LENGTH = 128
DEFAULT_LIST_LIMIT = 50
MAX_LIST_LIMIT = 500
DEFAULT_EVENT_LIMIT = 50
MAX_EVENT_LIMIT = 200


def can_transition(status_before: str, status_after: str) -> bool:
    """Whether the explicit lifecycle permits ``status_before -> status_after``."""
    return (status_before, status_after) in ALLOWED_TRANSITIONS


def transition_table() -> list[dict[str, str]]:
    """Machine-readable lifecycle table, safe to expose in API responses."""
    return [
        {"from": source, "to": target} for source, target in ALLOWED_TRANSITIONS
    ]


class StrictModel(BaseModel):
    """Reject unknown fields and non-finite numbers; never coerce types."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


def _require_aware(value: datetime, field: str = "observed_at") -> datetime:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone offset")
    return value


class TelemetryObservationIn(StrictModel):
    """Operational telemetry observation accepted from a collector."""

    observation_id: str = Field(min_length=1, max_length=200)
    observed_at: datetime
    service_name: str = Field(min_length=1, max_length=100)
    window_seconds: float = Field(strict=True, gt=0)
    request_count: int = Field(strict=True, ge=1)
    error_count: int = Field(strict=True, ge=0)
    error_rate_pct: float = Field(strict=True, ge=0, le=100)
    avg_latency_ms: float = Field(strict=True, ge=0)
    avg_success_latency_ms: float | None = Field(default=None, strict=True, ge=0)
    avg_error_latency_ms: float | None = Field(default=None, strict=True, ge=0)
    source_run: str | None = Field(default=None, min_length=1, max_length=300)

    @field_validator("observed_at")
    @classmethod
    def validate_observed_at(cls, value: datetime) -> datetime:
        return _require_aware(value)

    @field_validator("observation_id", "service_name", "source_run")
    @classmethod
    def validate_non_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @model_validator(mode="after")
    def validate_counts(self) -> TelemetryObservationIn:
        if self.error_count > self.request_count:
            raise ValueError("error_count cannot exceed request_count")
        return self


class TelemetryObservationOut(StrictModel):
    """Stored operational observation; contains no internal paths or row ids."""

    observation_id: str
    observed_at: datetime
    service_name: str
    window_seconds: float
    request_count: int
    error_count: int
    error_rate_pct: float
    avg_latency_ms: float
    avg_success_latency_ms: float | None = None
    avg_error_latency_ms: float | None = None
    source_run: str | None = None
    received_at: datetime


class TelemetryObservationAccepted(StrictModel):
    """Ingestion result: ``created`` stores a new row, ``already_recorded`` is a
    deterministic no-op for an identical redelivery."""

    status: Literal["created", "already_recorded"]
    observation: TelemetryObservationOut


class TelemetryObservationList(StrictModel):
    observations: list[TelemetryObservationOut]
    count: int
    limit: int


class AlertIn(StrictModel):
    """Normalized external alert; the only source of incident creation."""

    alert_id: str = Field(min_length=1, max_length=200)
    status: AlertStatus
    service_name: str = Field(min_length=1, max_length=100)
    severity: AlertSeverity
    condition: str = Field(min_length=1, max_length=300)
    summary: str = Field(min_length=1, max_length=1000)
    fired_at: datetime
    observation_id: str | None = Field(default=None, min_length=1, max_length=200)
    labels: dict[str, str] = Field(default_factory=dict)

    @field_validator("fired_at")
    @classmethod
    def validate_fired_at(cls, value: datetime) -> datetime:
        return _require_aware(value, "fired_at")

    @field_validator("alert_id", "service_name", "condition", "summary", "observation_id")
    @classmethod
    def validate_non_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("must not be blank")
        return value

    @field_validator("labels")
    @classmethod
    def validate_labels(cls, value: dict[str, str]) -> dict[str, str]:
        if len(value) > MAX_LABELS:
            raise ValueError(f"labels may contain at most {MAX_LABELS} entries")
        for key, item in value.items():
            if not isinstance(key, str) or not key.strip():
                raise ValueError("label keys must be non-empty strings")
            if not isinstance(item, str):
                raise ValueError(f"label {key!r} must be a string")
            if len(key) > MAX_LABEL_LENGTH or len(item) > MAX_LABEL_LENGTH:
                raise ValueError(
                    f"label keys and values may contain at most "
                    f"{MAX_LABEL_LENGTH} characters"
                )
        return value


class AlertOut(StrictModel):
    """Stored alert state, including its incident linkage (a reference only)."""

    alert_id: str
    status: AlertStatus
    service_name: str
    severity: AlertSeverity
    condition: str
    summary: str
    fired_at: datetime
    observation_id: str | None = None
    labels: dict[str, str]
    incident_id: str | None = None
    first_seen_at: datetime
    last_seen_at: datetime


class IncidentTrigger(StrictModel):
    """Originating alert identity preserved on the incident; never a payload copy."""

    alert_id: str
    condition: str
    summary: str
    observation_id: str | None = None


class IncidentEventOut(StrictModel):
    event_id: int
    incident_id: str
    sequence: int
    event_type: str
    status_before: str | None = None
    status_after: str
    actor: str
    reason: str | None = None
    created_at: datetime
    metadata: dict[str, Any]


class IncidentOut(StrictModel):
    incident_id: str
    service_name: str
    severity: AlertSeverity
    status: IncidentStatus
    trigger: IncidentTrigger
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime
    version: int


class IncidentDetail(IncidentOut):
    events: list[IncidentEventOut]
    event_count: int
    referenced_observation_ids: list[str]


class IncidentList(StrictModel):
    incidents: list[IncidentOut]
    count: int
    limit: int


class IncidentTransitionIn(StrictModel):
    """Explicit lifecycle request; invalid transitions are refused with 409."""

    target_status: IncidentStatus
    reason: str | None = Field(default=None, max_length=1000)
    actor: Actor

    @field_validator("reason")
    @classmethod
    def validate_reason(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("reason must not be blank when supplied")
        return value


class IncidentTransitionOut(StrictModel):
    incident: IncidentOut
    event: IncidentEventOut


class AlertIngestOut(StrictModel):
    """Alert ingestion result, including whether the state machine moved.

    The alert itself is always durably recorded; ``incident_transition`` reports
    what the explicit lifecycle permitted, so a resolution arriving while an
    incident is still ``OPEN`` is visible rather than silently repaired.
    """

    alert: AlertOut
    incident: IncidentOut | None = None
    incident_created: bool
    alert_recorded: bool = True
    incident_transition: dict[str, Any]
    event: IncidentEventOut | None = None


class AlertStateMachineOut(StrictModel):
    allowed_transitions: list[dict[str, str]]
    terminal_statuses: list[str]
