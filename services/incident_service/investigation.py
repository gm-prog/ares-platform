"""Phase 0.26 read-only investigation engine.

Pure, deterministic reasoning over Phase 0.25 evidence snapshots. Produces
evidence-bounded findings, patterns, hypotheses, and explicit gaps. Never
promotes correlation to causation, recommends remediation, or fabricates
unavailable evidence.

This module contains no HTTP, database, or I/O logic. It accepts validated
IncidentEvidenceSnapshot instances and returns typed InvestigationReport
instances. Given the same input, it always produces the same output.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from .schemas import (
    DataSufficiency,
    EvidenceReference,
    Finding,
    FindingMeasurement,
    IncidentEvidenceSnapshot,
    InvestigationReport,
    InvestigationSummary,
    INVESTIGATION_FORMAT_VERSION,
    MIN_OBSERVATIONS_PER_SIDE,
)


def _canonical_json(obj: dict[str, Any]) -> str:
    """Canonical JSON serialization for deterministic hashing.

    Sorted keys, compact separators, UTF-8 encoding. Used for investigation_sha256.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _investigation_sha256(report_body: dict[str, Any]) -> str:
    """SHA-256 over the canonical investigation report, excluding the hash field."""
    canonical = _canonical_json(report_body)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _classify_observations(
    observations: list[dict[str, Any]], anchor: datetime
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Classify observations into before, after, and straddling the anchor.

    An observation's measurement window is [observed_at - window_seconds, observed_at].
    - before: window ends before anchor (observed_at <= anchor)
    - after: window starts after anchor (observed_at - window_seconds > anchor)
    - straddling: window overlaps anchor (observed_at > anchor AND observed_at - window_seconds <= anchor)

    This ensures we don't silently count a straddling window as exclusively pre- or post-alert.
    """
    before = []
    after = []
    straddling = []

    for obs in observations:
        observed_at = obs["observed_at"]
        window_seconds = obs["window_seconds"]
        window_start = observed_at - timedelta(seconds=window_seconds)

        if observed_at <= anchor:
            before.append(obs)
        elif window_start > anchor:
            after.append(obs)
        else:
            # Window straddles the anchor
            straddling.append(obs)

    return before, after, straddling


def _compute_median(values: list[float]) -> float | None:
    """Compute median of a list of values. Returns None if empty."""
    if not values:
        return None
    sorted_values = sorted(values)
    n = len(sorted_values)
    mid = n // 2
    if n % 2 == 0:
        return (sorted_values[mid - 1] + sorted_values[mid]) / 2.0
    return sorted_values[mid]


def _analyze_error_rate_pattern(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    straddling: list[dict[str, Any]],
    anchor: datetime,
) -> Finding:
    """Analyze error-rate pattern around the anchor.

    Compares median error_rate_pct before and after the anchor. Reports direction
    and actual values. States explicitly that first_seen_at is when the alert was
    ingested, not necessarily when the underlying condition began.
    """
    rule_id = "error-rate-pattern"
    rule_version = 1
    finding_id = f"{rule_id}-v{rule_version}"

    before_values = [obs["error_rate_pct"] for obs in before]
    after_values = [obs["error_rate_pct"] for obs in after]

    before_median = _compute_median(before_values)
    after_median = _compute_median(after_values)

    supporting = []
    contradictory = []

    # Add references to observations used
    for obs in before:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="supporting",
            )
        )
    for obs in after:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="supporting",
            )
        )

    # Note straddling observations as context
    for obs in straddling:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="context",
            )
        )

    # Check sufficiency
    if len(before) < MIN_OBSERVATIONS_PER_SIDE or len(after) < MIN_OBSERVATIONS_PER_SIDE:
        return Finding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=rule_version,
            status="insufficient_evidence",
            title="Error rate pattern cannot be evaluated",
            description=(
                f"Insufficient observations to evaluate error-rate pattern: "
                f"{len(before)} before anchor, {len(after)} after anchor "
                f"(minimum {MIN_OBSERVATIONS_PER_SIDE} per side required). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began."
            ),
            direction="unknown",
            measurements=FindingMeasurement(
                before_value=before_median,
                after_value=after_median,
                before_count=len(before),
                after_count=len(after),
                unit="percent",
            ),
            supporting_evidence=supporting,
            contradictory_evidence=contradictory,
            limitations=[
                f"Need at least {MIN_OBSERVATIONS_PER_SIDE} observations per side",
                "first_seen_at is alert ingestion time, not condition start time",
            ],
        )

    # Compute direction
    if before_median is None or after_median is None:
        direction = "unknown"
        status = "insufficient_evidence"
        title = "Error rate pattern cannot be evaluated"
        description = "Cannot compute median error rates."
    else:
        delta = after_median - before_median
        if delta > 0.5:  # > 0.5% increase
            direction = "increasing"
            status = "observed"
            title = "Error rate increased after alert"
            description = (
                f"Median error rate increased from {before_median:.2f}% to "
                f"{after_median:.2f}% (delta: {delta:.2f}%). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began. This is a descriptive "
                f"pattern, not a causal claim."
            )
        elif delta < -0.5:  # > 0.5% decrease
            direction = "decreasing"
            status = "observed"
            title = "Error rate decreased after alert"
            description = (
                f"Median error rate decreased from {before_median:.2f}% to "
                f"{after_median:.2f}% (delta: {delta:.2f}%). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began. This is a descriptive "
                f"pattern, not a causal claim."
            )
        else:
            direction = "stable"
            status = "observed"
            title = "Error rate stable around alert"
            description = (
                f"Median error rate stable: {before_median:.2f}% before, "
                f"{after_median:.2f}% after (delta: {delta:.2f}%). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began."
            )

    return Finding(
        finding_id=finding_id,
        rule_id=rule_id,
        rule_version=rule_version,
        status=status,
        title=title,
        description=description,
        direction=direction,
        measurements=FindingMeasurement(
            before_value=before_median,
            after_value=after_median,
            before_count=len(before),
            after_count=len(after),
            delta=delta if before_median is not None and after_median is not None else None,
            unit="percent",
        ),
        supporting_evidence=supporting,
        contradictory_evidence=contradictory,
        limitations=[
            "first_seen_at is alert ingestion time, not condition start time",
            "Descriptive pattern only, not causal",
        ],
    )


def _analyze_latency_pattern(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    straddling: list[dict[str, Any]],
    anchor: datetime,
) -> Finding:
    """Analyze latency pattern around the anchor.

    Compares median avg_latency_ms before and after the anchor. Reports direction
    and actual values. Independently evaluated from error-rate finding.
    """
    rule_id = "latency-pattern"
    rule_version = 1
    finding_id = f"{rule_id}-v{rule_version}"

    before_values = [obs["avg_latency_ms"] for obs in before]
    after_values = [obs["avg_latency_ms"] for obs in after]

    before_median = _compute_median(before_values)
    after_median = _compute_median(after_values)

    supporting = []
    contradictory = []

    # Add references to observations used
    for obs in before:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="supporting",
            )
        )
    for obs in after:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="supporting",
            )
        )

    # Note straddling observations as context
    for obs in straddling:
        supporting.append(
            EvidenceReference(
                observation_id=obs["observation_id"],
                timestamp=obs["observed_at"].isoformat(),
                role="context",
            )
        )

    # Check sufficiency
    if len(before) < MIN_OBSERVATIONS_PER_SIDE or len(after) < MIN_OBSERVATIONS_PER_SIDE:
        return Finding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=rule_version,
            status="insufficient_evidence",
            title="Latency pattern cannot be evaluated",
            description=(
                f"Insufficient observations to evaluate latency pattern: "
                f"{len(before)} before anchor, {len(after)} after anchor "
                f"(minimum {MIN_OBSERVATIONS_PER_SIDE} per side required). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began."
            ),
            direction="unknown",
            measurements=FindingMeasurement(
                before_value=before_median,
                after_value=after_median,
                before_count=len(before),
                after_count=len(after),
                unit="ms",
            ),
            supporting_evidence=supporting,
            contradictory_evidence=contradictory,
            limitations=[
                f"Need at least {MIN_OBSERVATIONS_PER_SIDE} observations per side",
                "first_seen_at is alert ingestion time, not condition start time",
            ],
        )

    # Compute direction
    if before_median is None or after_median is None:
        direction = "unknown"
        status = "insufficient_evidence"
        title = "Latency pattern cannot be evaluated"
        description = "Cannot compute median latencies."
    else:
        delta = after_median - before_median
        # Use 10% threshold for latency changes
        threshold = max(before_median * 0.1, 10.0)  # At least 10ms absolute change
        if delta > threshold:
            direction = "increasing"
            status = "observed"
            title = "Latency increased after alert"
            description = (
                f"Median latency increased from {before_median:.2f}ms to "
                f"{after_median:.2f}ms (delta: {delta:.2f}ms). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began. This is a descriptive "
                f"pattern, not a causal claim."
            )
        elif delta < -threshold:
            direction = "decreasing"
            status = "observed"
            title = "Latency decreased after alert"
            description = (
                f"Median latency decreased from {before_median:.2f}ms to "
                f"{after_median:.2f}ms (delta: {delta:.2f}ms). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began. This is a descriptive "
                f"pattern, not a causal claim."
            )
        else:
            direction = "stable"
            status = "observed"
            title = "Latency stable around alert"
            description = (
                f"Median latency stable: {before_median:.2f}ms before, "
                f"{after_median:.2f}ms after (delta: {delta:.2f}ms). "
                f"first_seen_at is when the alert was ingested, not necessarily "
                f"when the underlying condition began."
            )

    return Finding(
        finding_id=finding_id,
        rule_id=rule_id,
        rule_version=rule_version,
        status=status,
        title=title,
        description=description,
        direction=direction,
        measurements=FindingMeasurement(
            before_value=before_median,
            after_value=after_median,
            before_count=len(before),
            after_count=len(after),
            delta=delta if before_median is not None and after_median is not None else None,
            unit="ms",
        ),
        supporting_evidence=supporting,
        contradictory_evidence=contradictory,
        limitations=[
            "first_seen_at is alert ingestion time, not condition start time",
            "Descriptive pattern only, not causal",
        ],
    )


def _analyze_joint_pattern(
    error_rate_finding: Finding, latency_finding: Finding
) -> Finding:
    """Analyze whether both metrics move in the same direction.

    Reports whether error rate and latency both increase, both decrease, or move
    in opposite directions. Does not treat this as causal evidence.
    """
    rule_id = "joint-metric-pattern"
    rule_version = 1
    finding_id = f"{rule_id}-v{rule_version}"

    error_direction = error_rate_finding.direction
    latency_direction = latency_finding.direction

    supporting = []
    contradictory = []

    # Reference the component findings
    supporting.append(
        EvidenceReference(
            role="supporting",
            timestamp=None,  # Will be filled from evidence
        )
    )

    # Check if either finding has insufficient evidence
    if error_rate_finding.status == "insufficient_evidence" or latency_finding.status == "insufficient_evidence":
        return Finding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=rule_version,
            status="insufficient_evidence",
            title="Joint metric pattern cannot be evaluated",
            description=(
                "Cannot evaluate joint pattern because one or both component "
                "findings have insufficient evidence."
            ),
            direction="unknown",
            supporting_evidence=supporting,
            contradictory_evidence=contradictory,
            limitations=[
                "Requires sufficient evidence for both error-rate and latency patterns",
            ],
        )

    # Determine joint direction
    if error_direction == "increasing" and latency_direction == "increasing":
        direction = "increasing"
        status = "observed"
        title = "Both error rate and latency increased"
        description = (
            "Both error rate and latency show increasing patterns after the alert. "
            "This is a descriptive observation, not a causal claim. The two metrics "
            "may be related, but correlation does not imply causation."
        )
    elif error_direction == "decreasing" and latency_direction == "decreasing":
        direction = "decreasing"
        status = "observed"
        title = "Both error rate and latency decreased"
        description = (
            "Both error rate and latency show decreasing patterns after the alert. "
            "This is a descriptive observation, not a causal claim."
        )
    elif error_direction in ("increasing", "decreasing") and latency_direction in (
        "increasing",
        "decreasing",
    ):
        direction = "unknown"
        status = "observed"
        title = "Error rate and latency moved in opposite directions"
        description = (
            f"Error rate {error_direction} while latency {latency_direction} after the alert. "
            "This is a descriptive observation, not a causal claim."
        )
    else:
        direction = "stable"
        status = "observed"
        title = "Metrics stable or mixed"
        description = (
            f"Error rate: {error_direction}, Latency: {latency_direction}. "
            "This is a descriptive observation, not a causal claim."
        )

    return Finding(
        finding_id=finding_id,
        rule_id=rule_id,
        rule_version=rule_version,
        status=status,
        title=title,
        description=description,
        direction=direction,
        supporting_evidence=supporting,
        contradictory_evidence=contradictory,
        limitations=[
            "Descriptive observation only, not causal",
            "Correlation does not imply causation",
        ],
    )


def _analyze_evidence_sufficiency(
    snapshot: IncidentEvidenceSnapshot,
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    straddling: list[dict[str, Any]],
) -> tuple[DataSufficiency, list[str]]:
    """Analyze evidence sufficiency and identify gaps."""
    gaps = []

    # Check observation counts
    observations_before = len(before)
    observations_after = len(after)
    observations_straddling = len(straddling)

    sufficient = (
        observations_before >= MIN_OBSERVATIONS_PER_SIDE
        and observations_after >= MIN_OBSERVATIONS_PER_SIDE
    )

    # Check trigger observation
    trigger_present = snapshot.telemetry.trigger_observation is not None

    # Check truncation
    truncated = snapshot.telemetry.truncated

    # Identify gaps
    if observations_before < MIN_OBSERVATIONS_PER_SIDE:
        gaps.append(
            f"Insufficient observations before anchor: {observations_before} "
            f"(minimum {MIN_OBSERVATIONS_PER_SIDE} required)"
        )
    if observations_after < MIN_OBSERVATIONS_PER_SIDE:
        gaps.append(
            f"Insufficient observations after anchor: {observations_after} "
            f"(minimum {MIN_OBSERVATIONS_PER_SIDE} required)"
        )
    if not trigger_present:
        gaps.append("Trigger observation not present in evidence")
    if truncated:
        gaps.append("Telemetry window truncated by limit")

    # Check unavailable modalities
    availability = snapshot.availability
    if not availability.logs.available:
        gaps.append(f"Logs unavailable: {availability.logs.reason}")
    if not availability.traces.available:
        gaps.append(f"Traces unavailable: {availability.traces.reason}")
    if not availability.service_topology.available:
        gaps.append(f"Service topology unavailable: {availability.service_topology.reason}")
    if not availability.deployment_history.available:
        gaps.append(f"Deployment history unavailable: {availability.deployment_history.reason}")
    if not availability.runbooks.available:
        gaps.append(f"Runbooks unavailable: {availability.runbooks.reason}")

    sufficiency = DataSufficiency(
        observations_before_anchor=observations_before,
        observations_after_anchor=observations_after,
        observations_straddling_anchor=observations_straddling,
        trigger_observation_present=trigger_present,
        telemetry_truncated=truncated,
        window_before_seconds=snapshot.telemetry.window.before_seconds,
        window_after_seconds=snapshot.telemetry.window.after_seconds,
        minimum_observations_per_side=MIN_OBSERVATIONS_PER_SIDE,
        sufficient_for_comparison=sufficient,
    )

    return sufficiency, gaps


def investigate(snapshot: IncidentEvidenceSnapshot) -> InvestigationReport:
    """Produce a deterministic investigation report from an evidence snapshot.

    This is the main entry point for the Phase 0.26 investigation engine. It
    consumes one exact Phase 0.25 evidence snapshot and produces a typed report
    with findings, data sufficiency, evidence gaps, and limitations.

    The report is deterministic: given the same snapshot, it always produces the
    same output. The investigation_sha256 field (when computed) binds the report
    to the exact evidence snapshot it reasoned over.

    The engine never promotes correlation to causation, recommends remediation,
    or fabricates unavailable evidence. All findings are evidence-bounded and
    traceable to named evidence in the snapshot.
    """
    # Extract anchor and observations
    anchor = snapshot.incident.first_seen_at
    observations = [obs.model_dump() for obs in snapshot.telemetry.observations]

    # Classify observations
    before, after, straddling = _classify_observations(observations, anchor)

    # Analyze patterns
    error_rate_finding = _analyze_error_rate_pattern(before, after, straddling, anchor)
    latency_finding = _analyze_latency_pattern(before, after, straddling, anchor)
    joint_finding = _analyze_joint_pattern(error_rate_finding, latency_finding)

    # Analyze evidence sufficiency
    sufficiency, evidence_gaps = _analyze_evidence_sufficiency(
        snapshot, before, after, straddling
    )

    # Collect all findings
    findings = [error_rate_finding, latency_finding, joint_finding]

    # Build summary
    summary = InvestigationSummary(
        error_rate_pattern=error_rate_finding.direction or "unknown",
        latency_pattern=latency_finding.direction or "unknown",
        joint_pattern=joint_finding.direction or "unknown",
        correlation_status=snapshot.correlation.status,
        evidence_gaps=evidence_gaps,
    )

    # Collect limitations
    limitations = [
        "Investigation is read-only and evidence-bounded",
        "Findings are descriptive patterns, not causal claims",
        "first_seen_at is alert ingestion time, not condition start time",
        "Logs, traces, topology, deployment history, and runbooks are not collected in Phase 0.25",
        "Correlation validates linkage consistency, not truthfulness of measurements",
        "evidence_sha256 is an integrity identifier, not an authenticity signature",
    ]

    # Add correlation-specific limitations
    if snapshot.correlation.status == "invalid":
        limitations.append("Correlation is invalid: linkage inconsistency detected")
    elif snapshot.correlation.status == "unknown":
        limitations.append("Correlation is unknown: cannot evaluate linkage from stored data")

    # Build report body (without hash)
    report_body = {
        "investigation_format_version": INVESTIGATION_FORMAT_VERSION,
        "incident_id": snapshot.incident.incident_id,
        "evidence_format_version": snapshot.evidence_format_version,
        "evidence_sha256": snapshot.evidence_sha256,
        "summary": summary.model_dump(),
        "findings": [f.model_dump() for f in findings],
        "data_sufficiency": sufficiency.model_dump(),
        "evidence_gaps": evidence_gaps,
        "limitations": limitations,
    }

    # Compute investigation hash
    investigation_hash = _investigation_sha256(report_body)

    # Build final report
    report = InvestigationReport(
        investigation_format_version=INVESTIGATION_FORMAT_VERSION,
        incident_id=snapshot.incident.incident_id,
        evidence_format_version=snapshot.evidence_format_version,
        evidence_sha256=snapshot.evidence_sha256,
        summary=summary,
        findings=findings,
        data_sufficiency=sufficiency,
        evidence_gaps=evidence_gaps,
        limitations=limitations,
        investigation_sha256=investigation_hash,
    )

    return report


__all__ = ["investigate", "INVESTIGATION_FORMAT_VERSION", "MIN_OBSERVATIONS_PER_SIDE"]
