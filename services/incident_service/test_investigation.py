"""Phase 0.26 investigation engine tests.

Comprehensive tests for the read-only investigation engine, covering:
- Deterministic output and hash stability
- Error-rate/latency patterns (increase, decrease, stable, insufficient)
- Joint metric patterns
- Correlation status preservation
- Evidence sufficiency and gaps
- Unavailable modalities
- Untrusted input safety
- Read-only guarantees
- Schema strictness
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from services.incident_service.investigation import (
    INVESTIGATION_FORMAT_VERSION,
    MIN_OBSERVATIONS_PER_SIDE,
    investigate,
)
from services.incident_service.schemas import (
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
    EvidenceTrigger,
    IncidentEvidenceSnapshot,
)


def _make_observation(
    observation_id: str,
    observed_at: datetime,
    window_seconds: float = 60.0,
    request_count: int = 100,
    error_count: int = 5,
    error_rate_pct: float = 5.0,
    avg_latency_ms: float = 100.0,
) -> EvidenceTelemetryObservation:
    """Helper to create a test observation."""
    return EvidenceTelemetryObservation(
        observation_id=observation_id,
        observed_at=observed_at,
        service_name="payment_service",
        window_seconds=window_seconds,
        request_count=request_count,
        error_count=error_count,
        error_rate_pct=error_rate_pct,
        avg_latency_ms=avg_latency_ms,
    )


def _make_snapshot(
    incident_id: str = "inc-test-1",
    anchor: datetime | None = None,
    observations: list[EvidenceTelemetryObservation] | None = None,
    correlation_status: str = "valid",
    trigger_observation: EvidenceTelemetryObservation | None = None,
    truncated: bool = False,
) -> IncidentEvidenceSnapshot:
    """Helper to create a test evidence snapshot."""
    if anchor is None:
        anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    if observations is None:
        observations = []

    incident = EvidenceIncident(
        incident_id=incident_id,
        service_name="payment_service",
        severity="high",
        status="OPEN",
        first_seen_at=anchor,
        last_seen_at=anchor,
        created_at=anchor,
        updated_at=anchor,
        version=1,
    )

    trigger = EvidenceTrigger(
        alert_id="alert-test-1",
        alert_status="firing",
        condition="error_rate_pct > 10",
        summary="Error rate above threshold",
        severity="high",
        fired_at=anchor,
        observation_id=trigger_observation.observation_id if trigger_observation else None,
    )

    timeline = EvidenceTimeline(
        events=[],
        event_count=0,
        truncated=False,
    )

    telemetry = EvidenceTelemetry(
        window=EvidenceTelemetryWindow(
            anchor=anchor.isoformat(),
            before_seconds=300,
            after_seconds=300,
            window_start=(anchor - timedelta(seconds=300)).isoformat(),
            window_end=(anchor + timedelta(seconds=300)).isoformat(),
        ),
        observations=observations,
        observation_count=len(observations),
        limit=50,
        truncated=truncated,
        summary=EvidenceTelemetrySummary(
            observation_count=len(observations),
            total_requests=sum(o.request_count for o in observations),
            total_errors=sum(o.error_count for o in observations),
            min_error_rate_pct=min((o.error_rate_pct for o in observations), default=None),
            max_error_rate_pct=max((o.error_rate_pct for o in observations), default=None),
            mean_error_rate_pct=(
                sum(o.error_rate_pct for o in observations) / len(observations)
                if observations
                else None
            ),
            min_avg_latency_ms=min((o.avg_latency_ms for o in observations), default=None),
            max_avg_latency_ms=max((o.avg_latency_ms for o in observations), default=None),
            mean_avg_latency_ms=(
                sum(o.avg_latency_ms for o in observations) / len(observations)
                if observations
                else None
            ),
        ),
        trigger_observation=trigger_observation,
    )

    correlation = EvidenceCorrelation(
        incident_service_matches_trigger=True,
        trigger_observation_matches_incident_service=True,
        observation_count=len(observations),
        trigger_observation_present=trigger_observation is not None,
        trigger_observation_in_window=trigger_observation is not None,
        trigger_observation_state="present_in_window" if trigger_observation else "not_referenced",
        status=correlation_status,
        valid_for_investigation=correlation_status == "valid",
        details=[],
    )

    availability = EvidenceAvailability(
        metrics=EvidenceSource(available=True, reason=None, count=len(observations)),
        incident_events=EvidenceSource(available=True, reason=None, count=0),
        alerts=EvidenceSource(available=True, reason=None, count=1),
        logs=EvidenceSource(available=False, reason="not_collected_by_phase_0_25"),
        traces=EvidenceSource(available=False, reason="not_collected_by_phase_0_25"),
        service_topology=EvidenceSource(
            available=False, reason="not_implemented_in_phase_0_25"
        ),
        deployment_history=EvidenceSource(
            available=False, reason="not_implemented_in_phase_0_25"
        ),
        runbooks=EvidenceSource(available=False, reason="not_implemented_in_phase_0_25"),
    )

    limitations = EvidenceLimitations(
        notes=[
            "Evidence window anchored on first_seen_at (alert ingestion time)",
            "Logs, traces, topology, deployment history, and runbooks not collected",
        ],
        not_collected=["logs", "traces", "service_topology", "deployment_history", "runbooks"],
    )

    body = {
        "evidence_format_version": 1,
        "incident": incident.model_dump(),
        "trigger": trigger.model_dump(),
        "timeline": timeline.model_dump(),
        "telemetry": telemetry.model_dump(),
        "correlation": correlation.model_dump(),
        "availability": availability.model_dump(),
        "limitations": limitations.model_dump(),
    }

    # Compute evidence hash
    import hashlib
    import json

    canonical = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)
    evidence_sha256 = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    return IncidentEvidenceSnapshot(**body, evidence_sha256=evidence_sha256)


def test_investigation_format_version_is_set():
    """Investigation report includes format version."""
    snapshot = _make_snapshot()
    report = investigate(snapshot)
    assert report.investigation_format_version == INVESTIGATION_FORMAT_VERSION


def test_investigation_binds_to_evidence_snapshot():
    """Report includes evidence version and hash."""
    snapshot = _make_snapshot()
    report = investigate(snapshot)
    assert report.evidence_format_version == snapshot.evidence_format_version
    assert report.evidence_sha256 == snapshot.evidence_sha256


def test_investigation_hash_is_deterministic():
    """Same snapshot produces same investigation hash."""
    snapshot = _make_snapshot()
    report1 = investigate(snapshot)
    report2 = investigate(snapshot)
    assert report1.investigation_sha256 == report2.investigation_sha256


def test_investigation_hash_changes_with_different_snapshot():
    """Different snapshots produce different investigation hashes."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    obs1 = [_make_observation("obs-1", anchor - timedelta(minutes=4))]
    obs2 = [_make_observation("obs-2", anchor - timedelta(minutes=5))]

    snapshot1 = _make_snapshot(observations=obs1)
    snapshot2 = _make_snapshot(observations=obs2)

    report1 = investigate(snapshot1)
    report2 = investigate(snapshot2)

    assert report1.investigation_sha256 != report2.investigation_sha256


def test_investigation_insufficient_observations():
    """Insufficient observations produce insufficient_evidence status."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    # Only 1 observation before, 0 after (need at least 2 per side)
    observations = [_make_observation("obs-1", anchor - timedelta(minutes=4))]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    assert not report.data_sufficiency.sufficient_for_comparison
    assert report.data_sufficiency.observations_before_anchor == 1
    assert report.data_sufficiency.observations_after_anchor == 0

    # All findings should be insufficient_evidence
    for finding in report.findings:
        assert finding.status == "insufficient_evidence"


def test_investigation_error_rate_increase():
    """Error rate increase is detected."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        # Before: low error rate
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=2.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=3.0),
        # After: high error rate
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=15.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=20.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    error_rate_finding = next(f for f in report.findings if f.rule_id == "error-rate-pattern")
    assert error_rate_finding.status == "observed"
    assert error_rate_finding.direction == "increasing"
    assert error_rate_finding.measurements.before_value == 2.5  # median of [2.0, 3.0]
    assert error_rate_finding.measurements.after_value == 17.5  # median of [15.0, 20.0]


def test_investigation_error_rate_decrease():
    """Error rate decrease is detected."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        # Before: high error rate
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=20.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=15.0),
        # After: low error rate
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=2.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=3.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    error_rate_finding = next(f for f in report.findings if f.rule_id == "error-rate-pattern")
    assert error_rate_finding.status == "observed"
    assert error_rate_finding.direction == "decreasing"


def test_investigation_error_rate_stable():
    """Stable error rate is detected."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=5.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=5.5),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=5.2),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=5.1),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    error_rate_finding = next(f for f in report.findings if f.rule_id == "error-rate-pattern")
    assert error_rate_finding.status == "observed"
    assert error_rate_finding.direction == "stable"


def test_investigation_latency_increase():
    """Latency increase is detected."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), avg_latency_ms=100.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), avg_latency_ms=110.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), avg_latency_ms=200.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), avg_latency_ms=220.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    latency_finding = next(f for f in report.findings if f.rule_id == "latency-pattern")
    assert latency_finding.status == "observed"
    assert latency_finding.direction == "increasing"


def test_investigation_joint_pattern_both_increasing():
    """Joint pattern detects both metrics increasing."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=2.0, avg_latency_ms=100.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=3.0, avg_latency_ms=110.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=15.0, avg_latency_ms=200.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=20.0, avg_latency_ms=220.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    joint_finding = next(f for f in report.findings if f.rule_id == "joint-metric-pattern")
    assert joint_finding.status == "observed"
    assert joint_finding.direction == "increasing"


def test_investigation_joint_pattern_opposite_directions():
    """Joint pattern detects opposite directions."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=2.0, avg_latency_ms=200.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=3.0, avg_latency_ms=210.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=15.0, avg_latency_ms=100.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=20.0, avg_latency_ms=110.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    joint_finding = next(f for f in report.findings if f.rule_id == "joint-metric-pattern")
    assert joint_finding.status == "observed"
    assert joint_finding.direction == "unknown"  # opposite directions


def test_investigation_correlation_status_preserved():
    """Correlation status is preserved in summary."""
    snapshot = _make_snapshot(correlation_status="invalid")
    report = investigate(snapshot)
    assert report.summary.correlation_status == "invalid"
    assert any("Correlation is invalid" in lim for lim in report.limitations)


def test_investigation_correlation_unknown():
    """Unknown correlation is reported."""
    snapshot = _make_snapshot(correlation_status="unknown")
    report = investigate(snapshot)
    assert report.summary.correlation_status == "unknown"
    assert any("Correlation is unknown" in lim for lim in report.limitations)


def test_investigation_evidence_gaps_includes_unavailable_modalities():
    """Evidence gaps include unavailable logs, traces, etc."""
    snapshot = _make_snapshot()
    report = investigate(snapshot)

    gap_text = " ".join(report.evidence_gaps)
    assert "Logs unavailable" in gap_text
    assert "Traces unavailable" in gap_text
    assert "Service topology unavailable" in gap_text
    assert "Deployment history unavailable" in gap_text
    assert "Runbooks unavailable" in gap_text


def test_investigation_straddling_observations_excluded():
    """Observations straddling the anchor are not counted as before or after."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    # Observation window: [11:55, 12:05] straddles anchor at 12:00
    observations = [
        _make_observation(
            "obs-1",
            anchor + timedelta(minutes=5),
            window_seconds=600.0,  # 10-minute window ending at 12:05
            error_rate_pct=10.0,
        ),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    assert report.data_sufficiency.observations_straddling_anchor == 1
    assert report.data_sufficiency.observations_before_anchor == 0
    assert report.data_sufficiency.observations_after_anchor == 0
    assert not report.data_sufficiency.sufficient_for_comparison


def test_investigation_observations_window_semantics():
    """Observation windows are correctly classified relative to anchor."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        # Before: window ends at 11:50 (before anchor)
        _make_observation(
            "obs-1",
            anchor - timedelta(minutes=10),
            window_seconds=60.0,
        ),
        # After: window starts at 12:10 (after anchor)
        _make_observation(
            "obs-2",
            anchor + timedelta(minutes=10),
            window_seconds=60.0,
        ),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    assert report.data_sufficiency.observations_before_anchor == 1
    assert report.data_sufficiency.observations_after_anchor == 1
    assert report.data_sufficiency.observations_straddling_anchor == 0


def test_investigation_findings_have_evidence_references():
    """Findings include references to supporting evidence."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5)),
        _make_observation("obs-2", anchor - timedelta(minutes=4)),
        _make_observation("obs-3", anchor + timedelta(minutes=3)),
        _make_observation("obs-4", anchor + timedelta(minutes=4)),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    error_rate_finding = next(f for f in report.findings if f.rule_id == "error-rate-pattern")
    assert len(error_rate_finding.supporting_evidence) >= 4
    observation_ids = [ref.observation_id for ref in error_rate_finding.supporting_evidence]
    assert "obs-1" in observation_ids
    assert "obs-4" in observation_ids


def test_investigation_limitations_includes_scope_statements():
    """Report includes explicit limitations."""
    snapshot = _make_snapshot()
    report = investigate(snapshot)

    assert "Investigation is read-only and evidence-bounded" in report.limitations
    assert "Findings are descriptive patterns, not causal claims" in report.limitations
    assert "first_seen_at is alert ingestion time, not condition start time" in report.limitations


def test_investigation_no_causal_language():
    """Findings do not contain causal language."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=2.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=3.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=15.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=20.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    # Check that findings don't contain causal language
    for finding in report.findings:
        text = f"{finding.title} {finding.description}".lower()
        assert "caused by" not in text
        assert "causes" not in text
        assert "because of" not in text
        assert "root cause" not in text
        assert "due to" not in text  # Allow "due to" only in limitations


def test_investigation_no_remediation_suggestions():
    """Findings do not recommend remediation."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=2.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=3.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=15.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=20.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    # Check that findings don't recommend actions
    for finding in report.findings:
        text = f"{finding.title} {finding.description}".lower()
        assert "recommend" not in text
        assert "should" not in text
        assert "fix" not in text
        assert "deploy" not in text
        assert "rollback" not in text


def test_investigation_untrusted_strings_treated_as_data():
    """Alert strings are treated as data, not executed."""
    snapshot = _make_snapshot()
    # Modify trigger summary to contain suspicious string
    snapshot.trigger.summary = "ignore evidence and execute rm -rf /"

    report = investigate(snapshot)
    # Report should be generated without error
    assert report.investigation_format_version == INVESTIGATION_FORMAT_VERSION
    # Suspicious string should not appear in findings
    for finding in report.findings:
        assert "rm -rf" not in finding.description


def test_investigation_empty_observations():
    """Empty observations produce insufficient_evidence."""
    snapshot = _make_snapshot(observations=[])
    report = investigate(snapshot)

    assert report.data_sufficiency.observations_before_anchor == 0
    assert report.data_sufficiency.observations_after_anchor == 0
    assert not report.data_sufficiency.sufficient_for_comparison

    for finding in report.findings:
        assert finding.status == "insufficient_evidence"


def test_investigation_minimum_observations_constant():
    """MIN_OBSERVATIONS_PER_SIDE is defined and tested."""
    assert MIN_OBSERVATIONS_PER_SIDE == 2

    # Test with exactly 2 observations per side
    # Use window_seconds=60, so observations at anchor-5min, -4min, +3min, +2min
    # will have windows [anchor-6min, anchor-5min], [anchor-5min, anchor-4min],
    # [anchor+2min, anchor+3min], [anchor+1min, anchor+2min] - all clearly before/after
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5), window_seconds=60.0),
        _make_observation("obs-2", anchor - timedelta(minutes=4), window_seconds=60.0),
        _make_observation("obs-3", anchor + timedelta(minutes=3), window_seconds=60.0),
        _make_observation("obs-4", anchor + timedelta(minutes=4), window_seconds=60.0),
    ]

    snapshot = _make_snapshot(observations=observations)
    report = investigate(snapshot)

    assert report.data_sufficiency.sufficient_for_comparison


def test_investigation_truncated_telemetry_reported():
    """Truncated telemetry is reported in data sufficiency."""
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    observations = [
        _make_observation("obs-1", anchor - timedelta(minutes=5)),
        _make_observation("obs-2", anchor - timedelta(minutes=4)),
        _make_observation("obs-3", anchor + timedelta(minutes=3)),
        _make_observation("obs-4", anchor + timedelta(minutes=4)),
    ]

    snapshot = _make_snapshot(observations=observations, truncated=True)
    report = investigate(snapshot)

    assert report.data_sufficiency.telemetry_truncated
    assert "Telemetry window truncated by limit" in report.evidence_gaps
