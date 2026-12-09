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

import pytest
from pydantic import ValidationError

from services.incident_service.investigation import (
    INVESTIGATION_FORMAT_VERSION,
    MIN_OBSERVATIONS_PER_SIDE,
    UnsupportedEvidenceFormatVersion,
    _analyze_joint_pattern,
    _correlation_is_usable_for_investigation,
    investigate,
)
from services.incident_service.schemas import (
    DataSufficiency,
    EvidenceAvailability,
    EvidenceCorrelation,
    EvidenceIncident,
    EvidenceLimitations,
    EvidenceReference,
    EvidenceSource,
    EvidenceTelemetry,
    EvidenceTelemetryObservation,
    EvidenceTelemetrySummary,
    EvidenceTelemetryWindow,
    EvidenceTimeline,
    EvidenceTrigger,
    Finding,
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


_AUTO = object()


def _make_snapshot(
    incident_id: str = "inc-test-1",
    anchor: datetime | None = None,
    observations: list[EvidenceTelemetryObservation] | None = None,
    correlation_status: str = "valid",
    trigger_observation: EvidenceTelemetryObservation | None = None,
    truncated: bool = False,
    timeline_truncated: bool = False,
    evidence_format_version: int = 1,
    correlation_overrides: dict | None = None,
    trigger_reference_id: object = _AUTO,
    alerts_available: bool = True,
) -> IncidentEvidenceSnapshot:
    """Helper to create a test evidence snapshot that obeys the 0.25 contract.

    The default correlation mirrors Phase 0.25 rather than asserting a blanket
    ``True``: with no trigger observation reference the observation check is
    not applicable (``"unknown"``) while the correlation is still ``valid``.
    """
    if anchor is None:
        anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    if observations is None:
        observations = []

    if trigger_reference_id is _AUTO:
        reference_id = (
            trigger_observation.observation_id if trigger_observation else None
        )
    else:
        reference_id = trigger_reference_id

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
        observation_id=reference_id,
    )

    timeline = EvidenceTimeline(
        events=[],
        event_count=3 if timeline_truncated else 0,
        truncated=timeline_truncated,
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

    if reference_id is None:
        correlation_fields = {
            "trigger_observation_matches_incident_service": "unknown",
            "trigger_observation_present": False,
            "trigger_observation_in_window": False,
            "trigger_observation_state": "not_referenced",
        }
    else:
        correlation_fields = {
            "trigger_observation_matches_incident_service": True,
            "trigger_observation_present": True,
            "trigger_observation_in_window": True,
            "trigger_observation_state": "present_in_window",
        }
    correlation_fields.update(
        incident_service_matches_trigger=True,
        observation_count=len(observations),
        status=correlation_status,
        valid_for_investigation=correlation_status == "valid",
        details=[],
    )
    correlation_fields.update(correlation_overrides or {})
    correlation = EvidenceCorrelation(**correlation_fields)

    availability = EvidenceAvailability(
        metrics=EvidenceSource(available=True, reason=None, count=len(observations)),
        incident_events=EvidenceSource(available=True, reason=None, count=0),
        alerts=EvidenceSource(
            available=alerts_available,
            reason=None if alerts_available else "trigger_alert_not_found",
            count=1 if alerts_available else None,
        ),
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
        telemetry_truncated=truncated,
        timeline_truncated=timeline_truncated,
    )

    body = {
        "evidence_format_version": evidence_format_version,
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


# --- Finding A: telemetry truncation fails closed -----------------------------


def _minimum_observations(*, increasing: bool = True, stable: bool = False):
    anchor = datetime(2026, 10, 21, 12, 0, 0, tzinfo=timezone.utc)
    if stable:
        before_err, after_err = [5.0, 5.5], [5.2, 5.1]
        before_lat, after_lat = [100.0, 105.0], [102.0, 103.0]
    elif increasing:
        before_err, after_err = [2.0, 3.0], [15.0, 20.0]
        before_lat, after_lat = [100.0, 110.0], [200.0, 220.0]
    else:
        before_err, after_err = [20.0, 15.0], [2.0, 3.0]
        before_lat, after_lat = [200.0, 210.0], [100.0, 110.0]
    return anchor, [
        _make_observation("obs-1", anchor - timedelta(minutes=5), error_rate_pct=before_err[0], avg_latency_ms=before_lat[0]),
        _make_observation("obs-2", anchor - timedelta(minutes=4), error_rate_pct=before_err[1], avg_latency_ms=before_lat[1]),
        _make_observation("obs-3", anchor + timedelta(minutes=3), error_rate_pct=after_err[0], avg_latency_ms=after_lat[0]),
        _make_observation("obs-4", anchor + timedelta(minutes=4), error_rate_pct=after_err[1], avg_latency_ms=after_lat[1]),
    ]


@pytest.mark.parametrize("kwargs", [{"increasing": True}, {"stable": True}])
def test_truncated_telemetry_blocks_conclusions(kwargs):
    """Finding A: truncated + minimum counts => insufficient, unknown, no pattern."""
    anchor, observations = _minimum_observations(**kwargs)
    report = investigate(_make_snapshot(observations=observations, truncated=True, anchor=anchor))
    assert report.data_sufficiency.telemetry_truncated is True
    assert report.data_sufficiency.sufficient_for_comparison is False
    assert "Telemetry truncation prevents a complete before/after comparison" in " ".join(report.limitations) or any("truncat" in lim.lower() for lim in report.limitations)
    for rule in ("error-rate-pattern", "latency-pattern", "joint-metric-pattern"):
        f = next(x for x in report.findings if x.rule_id == rule)
        assert f.status == "insufficient_evidence", rule
        assert f.direction == "unknown", rule
        assert f.status not in ("not_observed", "contradicted")
    assert report.summary.error_rate_pattern == "unknown"
    assert report.summary.latency_pattern == "unknown"
    assert report.summary.joint_pattern == "unknown"
    assert any("truncat" in lim.lower() for f in report.findings for lim in f.limitations)


def test_truncated_hash_deterministic_and_sensitive():
    anchor, observations = _minimum_observations()
    snap_t = _make_snapshot(observations=observations, truncated=True, anchor=anchor)
    assert investigate(snap_t).investigation_sha256 == investigate(snap_t).investigation_sha256
    snap_f = _make_snapshot(observations=observations, truncated=False, anchor=anchor)
    assert investigate(snap_t).investigation_sha256 != investigate(snap_f).investigation_sha256
    # Non-truncated control with minimum observations is evaluable.
    control = investigate(snap_f)
    assert control.data_sufficiency.sufficient_for_comparison is True
    assert next(f for f in control.findings if f.rule_id == "error-rate-pattern").status == "observed"


# --- Finding B: timeline truncation surfaced separately ----------------------


def test_timeline_truncation_reported_separately():
    _, observations = _minimum_observations()
    report = investigate(_make_snapshot(observations=observations, truncated=False, timeline_truncated=True))
    assert report.data_sufficiency.timeline_truncated is True
    assert report.data_sufficiency.telemetry_truncated is False
    assert "Incident timeline truncated by limit" in report.evidence_gaps
    # Telemetry-only comparison still evaluable.
    assert next(f for f in report.findings if f.rule_id == "error-rate-pattern").status == "observed"


def test_timeline_not_truncated_no_gap_and_hash_sensitive():
    _, observations = _minimum_observations()
    a = investigate(_make_snapshot(observations=observations, timeline_truncated=False))
    b = investigate(_make_snapshot(observations=observations, timeline_truncated=True))
    assert a.data_sufficiency.timeline_truncated is False
    assert "Incident timeline truncated by limit" not in a.evidence_gaps
    assert a.investigation_sha256 != b.investigation_sha256
    assert a.investigation_sha256 == investigate(_make_snapshot(observations=observations, timeline_truncated=False)).investigation_sha256


# --- Finding C: unsupported evidence version fails closed --------------------


@pytest.mark.parametrize("version", [2, 0])
def test_unsupported_evidence_version_rejected(version):
    snap = _make_snapshot(evidence_format_version=version)
    with pytest.raises(UnsupportedEvidenceFormatVersion) as exc:
        investigate(snap)
    assert str(version) in str(exc.value)
    assert isinstance(exc.value, ValueError)


def test_supported_evidence_version_accepted():
    assert investigate(_make_snapshot(evidence_format_version=1)).evidence_format_version == 1


# --- Finding D: every reference identifies real evidence ---------------------


def test_every_reference_has_stable_identifier():
    _, observations = _minimum_observations()
    for truncated, tl in [(False, False), (True, False), (False, True)]:
        report = investigate(_make_snapshot(observations=observations, truncated=truncated, timeline_truncated=tl))
        for f in report.findings:
            for ref in list(f.supporting_evidence) + list(f.contradictory_evidence):
                assert ref.observation_id is not None or ref.event_sequence is not None


def test_joint_references_real_deduped_deterministic():
    _, observations = _minimum_observations()
    report = investigate(_make_snapshot(observations=observations))
    joint = next(f for f in report.findings if f.rule_id == "joint-metric-pattern")
    ids = [r.observation_id for r in joint.supporting_evidence]
    assert ids  # non-empty, real
    assert set(ids) == {"obs-1", "obs-2", "obs-3", "obs-4"}
    assert len(ids) == len(set(ids))  # deduped
    report2 = investigate(_make_snapshot(observations=observations))
    joint2 = next(f for f in report2.findings if f.rule_id == "joint-metric-pattern")
    assert [(r.observation_id, r.role) for r in joint.supporting_evidence] == [(r.observation_id, r.role) for r in joint2.supporting_evidence]


def test_insufficient_joint_has_no_placeholder():
    report = investigate(_make_snapshot(observations=[]))
    joint = next(f for f in report.findings if f.rule_id == "joint-metric-pattern")
    assert joint.status == "insufficient_evidence"
    for ref in joint.supporting_evidence:
        assert ref.observation_id is not None or ref.event_sequence is not None


def test_evidence_reference_schema_requires_identifier():
    with pytest.raises(ValidationError):
        EvidenceReference(role="supporting", timestamp=None)
    assert EvidenceReference(observation_id="obs-1", role="supporting").observation_id == "obs-1"
    assert EvidenceReference(event_sequence=3, role="context").event_sequence == 3


# --- Finding E: joint truth table -------------------------------------------


def _component(rule, direction, status="observed"):
    fid = f"{rule}-v1"
    return Finding(finding_id=fid, rule_id=rule, rule_version=1, status=status,
                   title="t", description="d", direction=direction,
                   supporting_evidence=[EvidenceReference(observation_id="obs-1", role="supporting")])


@pytest.mark.parametrize("err,lat,expected,mixed", [
    ("increasing", "increasing", "increasing", False),
    ("decreasing", "decreasing", "decreasing", False),
    ("stable", "stable", "stable", False),
    ("increasing", "decreasing", "unknown", False),
    ("decreasing", "increasing", "unknown", False),
    ("stable", "increasing", "unknown", True),
    ("stable", "decreasing", "unknown", True),
    ("increasing", "stable", "unknown", True),
    ("decreasing", "stable", "unknown", True),
    ("unknown", "increasing", "unknown", False),
    ("increasing", "unknown", "unknown", False),
])
def test_joint_truth_table(err, lat, expected, mixed):
    joint = _analyze_joint_pattern(_component("error-rate-pattern", err), _component("latency-pattern", lat))
    assert joint.direction == expected
    assert joint.status == "observed"
    text = (joint.title + " " + joint.description).lower()
    if mixed:
        assert "mixed" in text
        assert err in text and lat in text
        assert joint.direction != "stable"
    else:
        assert "mixed" not in joint.title.lower()


def test_joint_insufficient_component_stays_insufficient():
    joint = _analyze_joint_pattern(_component("error-rate-pattern", "unknown", "insufficient_evidence"), _component("latency-pattern", "increasing"))
    assert joint.status == "insufficient_evidence"
    assert joint.direction == "unknown"
    # also verify DataSufficiency importable/constructible with new field
    ds = DataSufficiency(observations_before_anchor=2, observations_after_anchor=2, observations_straddling_anchor=0, trigger_observation_present=True, telemetry_truncated=False, timeline_truncated=False, correlation_valid_for_investigation=True, window_before_seconds=300, window_after_seconds=300, minimum_observations_per_side=2, sufficient_for_comparison=True)
    assert ds.timeline_truncated is False
    assert ds.correlation_valid_for_investigation is True


# --- Finding G: correlation validity gate ------------------------------------
#
# A metric comparison is classified only when the Phase 0.25 correlation is
# effectively valid, telemetry is untruncated, and the minimum before/after
# observations exist. Correlation validity is checked against the explicit
# contract fields, never inferred from timestamps or counts.


def _finding(report, rule_id):
    return next(f for f in report.findings if f.rule_id == rule_id)


def _assert_metrics_withheld(report, *, gap_prefix, source_status):
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    assert report.data_sufficiency.sufficient_for_comparison is False
    assert report.summary.correlation_status == source_status
    for rule in ("error-rate-pattern", "latency-pattern", "joint-metric-pattern"):
        finding = _finding(report, rule)
        assert finding.status == "insufficient_evidence", rule
        assert finding.direction == "unknown", rule
    assert report.summary.error_rate_pattern == "unknown"
    assert report.summary.latency_pattern == "unknown"
    assert report.summary.joint_pattern == "unknown"
    assert any(g.startswith(gap_prefix) for g in report.evidence_gaps)
    assert any(
        "Metric comparisons are not classified" in limitation
        for limitation in report.limitations
    )


def test_correlation_gate_accepts_valid_no_reference_case():
    """Phase 0.25's documented not-applicable case remains usable."""
    anchor, observations = _minimum_observations()
    snapshot = _make_snapshot(observations=observations, anchor=anchor)
    assert snapshot.trigger.observation_id is None
    assert snapshot.correlation.trigger_observation_matches_incident_service == "unknown"
    assert snapshot.correlation.trigger_observation_state == "not_referenced"
    assert _correlation_is_usable_for_investigation(snapshot) is True

    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is True
    assert report.data_sufficiency.sufficient_for_comparison is True
    assert _finding(report, "error-rate-pattern").status == "observed"
    assert _finding(report, "joint-metric-pattern").status == "observed"
    assert not any("Correlation invalid" in gap for gap in report.evidence_gaps)
    assert not any("Correlation unknown" in gap for gap in report.evidence_gaps)


def test_correlation_gate_accepts_referenced_same_service_observation():
    anchor, observations = _minimum_observations()
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=observations[0],
    )
    assert snapshot.correlation.trigger_observation_matches_incident_service is True
    assert _correlation_is_usable_for_investigation(snapshot) is True

    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is True
    assert report.data_sufficiency.sufficient_for_comparison is True
    assert _finding(report, "error-rate-pattern").status == "observed"
    assert _finding(report, "latency-pattern").status == "observed"


def test_correlation_gate_accepts_referenced_observation_outside_window():
    """A genuinely out-of-window reference is valid when its metadata agrees."""
    anchor, observations = _minimum_observations()
    trigger_outside_window = _make_observation(
        "obs-trigger-outside-window", anchor - timedelta(minutes=6)
    )
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=trigger_outside_window,
        correlation_overrides={
            "trigger_observation_in_window": False,
            "trigger_observation_state": "present_outside_window",
        },
    )
    assert _correlation_is_usable_for_investigation(snapshot) is True

    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is True
    assert report.data_sufficiency.sufficient_for_comparison is True
    assert _finding(report, "error-rate-pattern").status == "observed"
    assert _finding(report, "joint-metric-pattern").status == "observed"


def test_correlation_gate_rejects_in_window_boundary_marked_outside():
    """The inclusive window_start boundary must be classified as inside."""
    anchor, observations = _minimum_observations()
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=observations[0],  # exactly window_start
        correlation_overrides={
            "trigger_observation_in_window": False,
            "trigger_observation_state": "present_outside_window",
        },
    )

    assert _correlation_is_usable_for_investigation(snapshot) is False
    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    assert report.data_sufficiency.sufficient_for_comparison is False
    assert _finding(report, "error-rate-pattern").status == "insufficient_evidence"


def test_correlation_gate_rejects_outside_observation_marked_inside():
    """A matching pair of 'inside' metadata fields cannot override the timestamp."""
    anchor, observations = _minimum_observations()
    trigger_outside_window = _make_observation(
        "obs-trigger-outside-window", anchor - timedelta(minutes=6)
    )
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=trigger_outside_window,
        correlation_overrides={
            "trigger_observation_in_window": True,
            "trigger_observation_state": "present_in_window",
        },
    )

    assert _correlation_is_usable_for_investigation(snapshot) is False
    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    assert report.data_sufficiency.sufficient_for_comparison is False
    assert _finding(report, "error-rate-pattern").status == "insufficient_evidence"


def test_invalid_correlation_blocks_metric_conclusions():
    anchor, observations = _minimum_observations()
    report = investigate(
        _make_snapshot(
            observations=observations, anchor=anchor, correlation_status="invalid"
        )
    )
    _assert_metrics_withheld(
        report, gap_prefix="Correlation invalid", source_status="invalid"
    )
    assert any("Correlation is invalid" in lim for lim in report.limitations)


def test_cross_service_trigger_observation_blocks_conclusions():
    """A referenced observation for another service invalidates the linkage."""
    anchor, observations = _minimum_observations()
    cross_service = observations[0].model_copy(
        update={"service_name": "inventory_service"}
    )
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=cross_service,
        correlation_status="invalid",
        correlation_overrides={"trigger_observation_matches_incident_service": False},
    )
    assert _correlation_is_usable_for_investigation(snapshot) is False
    _assert_metrics_withheld(
        investigate(snapshot), gap_prefix="Correlation invalid", source_status="invalid"
    )


def test_unknown_correlation_blocks_metric_conclusions():
    anchor, observations = _minimum_observations()
    report = investigate(
        _make_snapshot(
            observations=observations, anchor=anchor, correlation_status="unknown"
        )
    )
    _assert_metrics_withheld(
        report, gap_prefix="Correlation unknown", source_status="unknown"
    )
    assert any("Correlation is unknown" in lim for lim in report.limitations)


@pytest.mark.parametrize(
    "reference,overrides",
    [
        # status claims invalid but the validity flag claims true
        (False, {"status": "invalid", "valid_for_investigation": True}),
        # status claims valid but the canonical validity flag is false
        (False, {"valid_for_investigation": False}),
        # status claims valid but the incident/trigger service check fails
        (False, {"incident_service_matches_trigger": False}),
        (False, {"incident_service_matches_trigger": "unknown"}),
        # referenced observation with a non-passing service match
        (True, {"trigger_observation_matches_incident_service": "unknown"}),
        (True, {"trigger_observation_matches_incident_service": False}),
        (True, {"trigger_observation_present": False}),
        (True, {"trigger_observation_state": "not_referenced"}),
        (True, {"trigger_observation_in_window": False}),
        # no reference, but the metadata presents one as present
        (False, {"trigger_observation_state": "present_in_window"}),
        (False, {"trigger_observation_present": True}),
        (False, {"trigger_observation_in_window": True}),
    ],
)
def test_correlation_gate_rejects_contradictory_metadata(reference, overrides):
    anchor, observations = _minimum_observations()
    trigger = observations[0] if reference else None
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=trigger,
        correlation_overrides=overrides,
    )
    assert _correlation_is_usable_for_investigation(snapshot) is False
    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    assert report.data_sufficiency.sufficient_for_comparison is False
    for rule in ("error-rate-pattern", "latency-pattern", "joint-metric-pattern"):
        finding = _finding(report, rule)
        assert finding.status == "insufficient_evidence", rule
        assert finding.direction == "unknown", rule
    # The gap distinguishes the source verdict from contradictory metadata.
    expected_gap = {
        "invalid": "Correlation invalid",
        "unknown": "Correlation unknown",
    }.get(snapshot.correlation.status, "Correlation metadata is internally inconsistent")
    assert any(gap.startswith(expected_gap) for gap in report.evidence_gaps)
    assert any(
        "Metric comparisons are not classified" in limitation
        for limitation in report.limitations
    )


def test_correlation_gate_rejects_mismatched_reference_identifier():
    anchor, observations = _minimum_observations()
    snapshot = _make_snapshot(
        observations=observations,
        anchor=anchor,
        trigger_observation=observations[0],
        trigger_reference_id="obs-not-in-telemetry",
    )
    assert _correlation_is_usable_for_investigation(snapshot) is False
    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    for rule in ("error-rate-pattern", "latency-pattern", "joint-metric-pattern"):
        assert _finding(report, rule).status == "insufficient_evidence"


def test_correlation_gate_rejects_unavailable_trigger_alert():
    """A constructed snapshot cannot claim valid linkage without its alert."""
    anchor, observations = _minimum_observations()
    snapshot = _make_snapshot(
        observations=observations, anchor=anchor, alerts_available=False
    )
    assert snapshot.correlation.status == "valid"
    assert _correlation_is_usable_for_investigation(snapshot) is False
    report = investigate(snapshot)
    assert report.data_sufficiency.correlation_valid_for_investigation is False
    assert _finding(report, "joint-metric-pattern").status == "insufficient_evidence"


def test_timeline_truncation_does_not_block_valid_correlation():
    anchor, observations = _minimum_observations()
    report = investigate(
        _make_snapshot(
            observations=observations, anchor=anchor, timeline_truncated=True
        )
    )
    assert report.data_sufficiency.correlation_valid_for_investigation is True
    assert report.data_sufficiency.sufficient_for_comparison is True
    assert _finding(report, "error-rate-pattern").status == "observed"
    assert "Incident timeline truncated by limit" in report.evidence_gaps


def test_invalid_correlation_and_truncation_report_both_reasons():
    anchor, observations = _minimum_observations()
    report = investigate(
        _make_snapshot(
            observations=observations,
            anchor=anchor,
            truncated=True,
            correlation_status="invalid",
        )
    )
    error_rate = _finding(report, "error-rate-pattern")
    text = (error_rate.description + " " + " ".join(error_rate.limitations)).lower()
    assert "truncat" in text
    assert "correlation" in text
    assert error_rate.status == "insufficient_evidence"
    assert error_rate.direction == "unknown"


def test_correlation_gate_changes_report_hash_deterministically():
    anchor, observations = _minimum_observations()
    valid = _make_snapshot(observations=observations, anchor=anchor)
    invalid = _make_snapshot(
        observations=observations, anchor=anchor, correlation_status="invalid"
    )
    first = investigate(valid)
    second = investigate(valid)
    gated = investigate(invalid)
    assert first.investigation_sha256 == second.investigation_sha256
    assert first.investigation_sha256 != gated.investigation_sha256
    assert first.data_sufficiency.sufficient_for_comparison is True
    assert gated.data_sufficiency.sufficient_for_comparison is False
