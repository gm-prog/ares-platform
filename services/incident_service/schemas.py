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

#: Evidence snapshot contract version (Phase 0.25). Bumped only when the evidence
#: schema changes, so a consumer can fail clearly instead of guessing.
EVIDENCE_FORMAT_VERSION = 1

#: Bounded telemetry evidence window around the incident's first trigger time.
DEFAULT_EVIDENCE_BEFORE_SECONDS = 300
DEFAULT_EVIDENCE_AFTER_SECONDS = 300
MAX_EVIDENCE_WINDOW_SECONDS = 900
DEFAULT_EVIDENCE_LIMIT = 50
MAX_EVIDENCE_LIMIT = 100

#: Reason codes for evidence sources this phase deliberately does not collect.
EVIDENCE_NOT_COLLECTED = "not_collected_by_phase_0_25"
EVIDENCE_NOT_IMPLEMENTED = "not_implemented_in_phase_0_25"

#: Correlation verdicts. ``unknown`` means a check could not be evaluated from the
#: stored data; it is never treated as a pass.
CORRELATION_VALID = "valid"
CORRELATION_INVALID = "invalid"
CORRELATION_UNKNOWN = "unknown"

#: Trigger-observation states, so a missing reference is never silently hidden.
TRIGGER_OBSERVATION_IN_WINDOW = "present_in_window"
TRIGGER_OBSERVATION_OUTSIDE_WINDOW = "present_outside_window"
TRIGGER_OBSERVATION_NOT_FOUND = "referenced_not_found"
TRIGGER_OBSERVATION_NOT_REFERENCED = "not_referenced"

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


def _require_string_datetime(value: object, field: str) -> str:
    """Reject non-string datetime inputs and numeric timestamp strings.

    Pydantic's default ``datetime`` coercion accepts numeric Unix timestamps
    (int, float) and numeric strings like ``"1696420800"``, silently converting
    them to timezone-aware datetimes. The incident service contract requires
    explicit ISO 8601 date-time strings with timezone information; numeric
    representations are rejected to prevent ambiguous or unintended values
    from entering the operational record.
    """
    if not isinstance(value, str):
        raise ValueError(
            f"{field} must be an ISO 8601 date-time string, not {type(value).__name__}"
        )
    # Reject numeric timestamp representations, including scientific notation
    # (e.g. "1.6964208e9") and surrounding whitespace, before datetime coercion.
    # This intentionally recognizes numeric literals only; ordinary date-time
    # strings contain date/time separators and therefore do not match.
    candidate = value.strip()
    if candidate[:1] in {"+", "-"}:
        candidate = candidate[1:]
    mantissa, exponent_marker, exponent = candidate.lower().partition("e")
    if exponent_marker and exponent[:1] in {"+", "-"}:
        exponent = exponent[1:]
    mantissa_digits = mantissa.replace(".", "")
    numeric_mantissa = (
        bool(mantissa_digits)
        and mantissa.count(".") <= 1
        and mantissa_digits.isascii()
        and mantissa_digits.isdigit()
    )
    numeric_exponent = not exponent_marker or (
        bool(exponent) and exponent.isascii() and exponent.isdigit()
    )
    if numeric_mantissa and numeric_exponent:
        raise ValueError(
            f"{field} must be an ISO 8601 date-time string, not a numeric timestamp"
        )
    return value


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

    @field_validator("observed_at", mode="before")
    @classmethod
    def validate_observed_at_raw(cls, value: object) -> object:
        return _require_string_datetime(value, "observed_at")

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

    @field_validator("fired_at", mode="before")
    @classmethod
    def validate_fired_at_raw(cls, value: object) -> object:
        return _require_string_datetime(value, "fired_at")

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


#: A correlation check either passes, fails, or cannot be evaluated.
CheckResult = bool | Literal["unknown"]


class EvidenceIncident(StrictModel):
    """Incident identity, exactly the operational metadata Phase 0.24 stores.

    Deliberately no diagnosis, confidence, or recommended-action field: this
    phase assembles evidence and stops there.
    """

    incident_id: str
    service_name: str
    severity: AlertSeverity
    status: IncidentStatus
    first_seen_at: datetime
    last_seen_at: datetime
    created_at: datetime
    updated_at: datetime
    version: int


class EvidenceTrigger(StrictModel):
    """The alert that created the incident; the only incident-creation mechanism.

    An observation reference is preserved when present and explicit ``None`` when
    the alert carried none. It is never inferred from nearby telemetry.
    """

    alert_id: str
    alert_status: str | None = None
    condition: str | None = None
    summary: str | None = None
    severity: str | None = None
    fired_at: datetime | None = None
    observation_id: str | None = None


class EvidenceTimelineEvent(StrictModel):
    """One append-only incident event, without internal row identifiers."""

    sequence: int
    event_type: str
    status_before: str | None = None
    status_after: str
    actor: str
    reason: str | None = None
    created_at: datetime


class EvidenceTimeline(StrictModel):
    events: list[EvidenceTimelineEvent]
    event_count: int
    truncated: bool = False


class EvidenceTelemetryObservation(StrictModel):
    """Operational telemetry only.

    The experimental/evidence fields of the Phase 0.15-0.23 pipelines
    (``experiment_phase``, ``fault_latency_ms``, ``fault_error_rate_pct``,
    ``cpu_usage_pct``, ``packet_loss_pct``, ``detector_result``,
    ``detector_skip_reason``) are not part of this contract and cannot appear here.
    """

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


class EvidenceTelemetryWindow(StrictModel):
    """The explicit, bounded window the observations were selected from."""

    anchor: str
    before_seconds: int
    after_seconds: int
    window_start: datetime
    window_end: datetime


class EvidenceTelemetrySummary(StrictModel):
    """Descriptive measurements over the selected observations.

    These are arithmetic summaries of stored values. They carry no anomaly,
    root-cause, or causal semantics. A statistic over zero observations is
    ``None`` rather than ``0``, so absence is never reported as a measurement.
    """

    observation_count: int
    total_requests: int
    total_errors: int
    min_error_rate_pct: float | None = None
    max_error_rate_pct: float | None = None
    mean_error_rate_pct: float | None = None
    min_avg_latency_ms: float | None = None
    max_avg_latency_ms: float | None = None
    mean_avg_latency_ms: float | None = None


class EvidenceTelemetry(StrictModel):
    window: EvidenceTelemetryWindow
    observations: list[EvidenceTelemetryObservation]
    observation_count: int
    limit: int
    truncated: bool = False
    summary: EvidenceTelemetrySummary
    trigger_observation: EvidenceTelemetryObservation | None = None


class EvidenceCorrelation(StrictModel):
    """How the incident, its trigger alert, and the referenced observation line up.

    ``status`` is ``invalid`` when a stored check definitively fails, ``unknown``
    when a check cannot be evaluated from stored data, and ``valid`` only when
    every applicable check passes. ``valid_for_investigation`` is true only for
    ``valid``: inconsistent stored data is reported, never repaired.
    """

    incident_service_matches_trigger: CheckResult
    trigger_observation_matches_incident_service: CheckResult
    observation_count: int
    trigger_observation_present: bool
    trigger_observation_in_window: bool
    trigger_observation_state: str
    status: Literal["valid", "invalid", "unknown"]
    valid_for_investigation: bool
    details: list[str]


class EvidenceSource(StrictModel):
    """Availability of one evidence source; absence is explicit, never implied."""

    available: bool
    reason: str | None = None
    count: int | None = None


class EvidenceAvailability(StrictModel):
    metrics: EvidenceSource
    incident_events: EvidenceSource
    alerts: EvidenceSource
    logs: EvidenceSource
    traces: EvidenceSource
    service_topology: EvidenceSource
    deployment_history: EvidenceSource
    runbooks: EvidenceSource


class EvidenceLimitations(StrictModel):
    notes: list[str]
    not_collected: list[str]
    telemetry_truncated: bool = False
    timeline_truncated: bool = False


class IncidentEvidenceBody(StrictModel):
    """The canonical evidence content, before the integrity hash is attached."""

    evidence_format_version: int
    incident: EvidenceIncident
    trigger: EvidenceTrigger
    timeline: EvidenceTimeline
    telemetry: EvidenceTelemetry
    correlation: EvidenceCorrelation
    availability: EvidenceAvailability
    limitations: EvidenceLimitations


class IncidentEvidenceSnapshot(IncidentEvidenceBody):
    """The evidence body plus its deterministic integrity identifier.

    ``evidence_sha256`` detects accidental change; it is not an authenticity
    signature and proves nothing about who produced the document.
    """

    evidence_sha256: str


# --- Phase 0.26 investigation report schemas ---

#: Investigation report format version. Bumped only when the report schema
#: changes, so a consumer can fail clearly instead of guessing.
INVESTIGATION_FORMAT_VERSION = 1

#: Minimum observations required on each side of the anchor for a before/after
#: comparison to be considered sufficient evidence. This is a data-sufficiency
#: guard, not a statistical significance threshold.
MIN_OBSERVATIONS_PER_SIDE = 2

#: Finding statuses. Each has precise semantics:
#: - observed: the pattern satisfies its documented rule with sufficient evidence
#: - not_observed: evidence is sufficient to evaluate the rule, and the pattern is absent
#: - contradicted: explicit evidence contradicts a specific proposition
#: - insufficient_evidence: cannot evaluate the rule due to missing/insufficient data
FindingStatus = Literal["observed", "not_observed", "contradicted", "insufficient_evidence"]

#: Metric direction for pattern findings
MetricDirection = Literal["increasing", "decreasing", "stable", "unknown"]


class EvidenceReference(StrictModel):
    """A pointer to specific evidence supporting or contradicting a finding.

    Every reference must identify real evidence via a stable identifier:
    an ``observation_id`` (telemetry) or an ``event_sequence`` (incident
    timeline). A ``timestamp`` may supplement an identifier but is never the
    only identity; an empty reference pointing at nothing is invalid.
    """

    observation_id: str | None = None
    event_sequence: int | None = None
    timestamp: str | None = None
    role: Literal["supporting", "contradictory", "context"]

    @model_validator(mode="after")
    def _require_stable_identifier(self) -> EvidenceReference:
        if self.observation_id is None and self.event_sequence is None:
            raise ValueError(
                "evidence reference must identify an observation_id or an "
                "event_sequence; a timestamp alone does not identify evidence"
            )
        return self


class FindingMeasurement(StrictModel):
    """Actual numeric measurements for a finding, so clients can audit comparisons."""

    before_value: float | None = None
    after_value: float | None = None
    before_count: int | None = None
    after_count: int | None = None
    delta: float | None = None
    unit: str | None = None


class Finding(StrictModel):
    """One observable pattern, hypothesis, or gap in the evidence.

    Each finding is traceable to named evidence and includes the rule that
    produced it, its status, and references to supporting/contradictory evidence.
    Findings never promote correlation to causation or recommend remediation.
    """

    finding_id: str
    rule_id: str
    rule_version: int
    status: FindingStatus
    title: str
    description: str
    direction: MetricDirection | None = None
    measurements: FindingMeasurement | None = None
    supporting_evidence: list[EvidenceReference] = []
    contradictory_evidence: list[EvidenceReference] = []
    limitations: list[str] = []


class DataSufficiency(StrictModel):
    """Coverage and sufficiency of the evidence used in the investigation.

    ``correlation_valid_for_investigation`` is the *effective* Phase 0.26 gate:
    it is true only when the Phase 0.25 correlation is genuinely valid for
    reasoning and its fields agree with the trigger reference in the snapshot.
    It can be false even when the source's ``valid_for_investigation`` claims
    true, because contradictory metadata fails closed.

    ``sufficient_for_comparison`` requires minimum before/after observations,
    untruncated telemetry, *and* an effective correlation validity of true.
    """

    observations_before_anchor: int
    observations_after_anchor: int
    observations_straddling_anchor: int
    trigger_observation_present: bool
    telemetry_truncated: bool
    timeline_truncated: bool
    correlation_valid_for_investigation: bool
    window_before_seconds: int
    window_after_seconds: int
    minimum_observations_per_side: int
    sufficient_for_comparison: bool


class InvestigationSummary(StrictModel):
    """Concise neutral summary of the investigation findings."""

    error_rate_pattern: MetricDirection
    latency_pattern: MetricDirection
    joint_pattern: MetricDirection
    correlation_status: str
    evidence_gaps: list[str]


class InvestigationReport(StrictModel):
    """Phase 0.26 read-only investigation report.

    The report consumes one exact Phase 0.25 evidence snapshot and produces
    deterministic, evidence-bounded findings. It distinguishes facts, patterns,
    hypotheses, gaps, and unknowns. It never promotes correlation to causation,
    recommends remediation, or fabricates unavailable evidence.
    """

    investigation_format_version: int
    incident_id: str
    evidence_format_version: int
    evidence_sha256: str
    summary: InvestigationSummary
    findings: list[Finding]
    data_sufficiency: DataSufficiency
    evidence_gaps: list[str]
    limitations: list[str]
    investigation_sha256: str | None = None


# --- Phase 0.27 bounded remediation planning schemas ---------------------------

#: Version of the deterministic, non-executable remediation planning contract.
REMEDIATION_PLAN_FORMAT_VERSION = 1

RemediationPlanStatus = Literal["blocked", "review_required"]
RemediationStepKind = Literal[
    "preserve_evidence",
    "collect_evidence",
    "human_review",
    "hold",
]


class RemediationPlanStep(StrictModel):
    """One bounded, manual planning step; no step is executable."""

    step_id: str
    kind: RemediationStepKind
    title: str
    rationale: str
    instructions: list[str] = Field(min_length=1, max_length=8)
    required_evidence: list[str] = Field(default_factory=list, max_length=12)
    supporting_finding_ids: list[str] = Field(default_factory=list, max_length=3)
    human_approval_required: Literal[True] = True
    execution_allowed: Literal[False] = False


class RemediationPlan(StrictModel):
    """Phase 0.27 plan bound to one exact evidence and investigation report."""

    remediation_plan_format_version: Literal[1]
    incident_id: str
    evidence_format_version: Literal[1]
    evidence_sha256: str
    investigation_format_version: Literal[1]
    investigation_sha256: str
    status: RemediationPlanStatus
    summary: str
    blocking_reasons: list[str] = Field(default_factory=list, max_length=16)
    missing_evidence_sources: list[str] = Field(default_factory=list, max_length=5)
    remediation_authorized: Literal[False] = False
    execution_allowed: Literal[False] = False
    steps: list[RemediationPlanStep] = Field(min_length=3, max_length=4)
    limitations: list[str] = Field(min_length=1, max_length=8)
    remediation_plan_sha256: str
