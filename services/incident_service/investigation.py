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
    CORRELATION_VALID,
    EVIDENCE_FORMAT_VERSION,
    TRIGGER_OBSERVATION_IN_WINDOW,
    TRIGGER_OBSERVATION_NOT_REFERENCED,
    TRIGGER_OBSERVATION_OUTSIDE_WINDOW,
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


class UnsupportedEvidenceFormatVersion(ValueError):
    """The evidence snapshot's format version is not supported by this engine.

    Raised by :func:`investigate` before any interpretation when
    ``evidence_format_version`` is not exactly ``EVIDENCE_FORMAT_VERSION``.
    The engine never coerces, defaults, or reinterprets an unsupported
    evidence contract; it fails closed.
    """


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


def _correlation_is_usable_for_investigation(
    snapshot: IncidentEvidenceSnapshot,
) -> bool:
    """Whether the Phase 0.25 correlation is effectively valid for reasoning.

    Pure, deterministic, and coordinated with (never substituting for) the
    Phase 0.25 contract: ``valid_for_investigation`` is the canonical gate, but
    a malformed or contradictory in-memory snapshot must fail closed. Every
    field below is a stored contract value; nothing is inferred from timestamp
    proximity, observation counts, identifier prefixes, or free-text details.

    The one documented exception is preserved: when the trigger alert carries
    no observation reference, the observation check is not applicable, so
    ``trigger_observation_matches_incident_service`` is ``"unknown"`` and the
    state is ``not_referenced`` while the correlation is still ``valid``.
    """
    correlation = snapshot.correlation

    # The canonical Phase 0.25 decisions, checked by identity so a truthy
    # non-boolean value cannot pass the gate.
    if correlation.valid_for_investigation is not True:
        return False
    if correlation.status != CORRELATION_VALID:
        return False
    if correlation.incident_service_matches_trigger is not True:
        return False
    # If Phase 0.25 reports the trigger alert itself unavailable, a fabricated
    # ``valid`` status cannot make the linkage usable.
    if snapshot.availability.alerts.available is not True:
        return False

    trigger_observation_id = snapshot.trigger.observation_id
    referenced_observation = snapshot.telemetry.trigger_observation

    if trigger_observation_id is None:
        # Documented Phase 0.25 not-applicable case: no observation reference.
        if correlation.trigger_observation_matches_incident_service != "unknown":
            return False
        if correlation.trigger_observation_state != TRIGGER_OBSERVATION_NOT_REFERENCED:
            return False
        if correlation.trigger_observation_present is not False:
            return False
        if correlation.trigger_observation_in_window is not False:
            return False
        return referenced_observation is None

    # A referenced observation must resolve to exactly the referenced record and
    # match the incident's service. Temporal membership is independent: an
    # observation outside the telemetry window is still correlated when its
    # service matches and the state/window flags agree.
    if correlation.trigger_observation_matches_incident_service is not True:
        return False
    if correlation.trigger_observation_present is not True:
        return False
    if referenced_observation is None:
        return False
    if referenced_observation.observation_id != trigger_observation_id:
        return False
    if referenced_observation.service_name != snapshot.incident.service_name:
        return False
    # Temporal membership is part of the correlation contract, not merely a
    # pair of metadata fields that can agree with each other while both are
    # wrong. Recompute it from the referenced record and the exact inclusive
    # bounds used to assemble this evidence snapshot.
    telemetry_window = snapshot.telemetry.window
    try:
        expected_in_window = (
            telemetry_window.window_start
            <= referenced_observation.observed_at
            <= telemetry_window.window_end
        )
    except TypeError:
        # Mixed naive/aware timestamps cannot establish a trustworthy boundary.
        return False

    expected_state = (
        TRIGGER_OBSERVATION_IN_WINDOW
        if expected_in_window
        else TRIGGER_OBSERVATION_OUTSIDE_WINDOW
    )
    if correlation.trigger_observation_in_window is not expected_in_window:
        return False
    return correlation.trigger_observation_state == expected_state


def _correlation_blocker(snapshot: IncidentEvidenceSnapshot) -> str | None:
    """Deterministic reason the correlation gate failed, or ``None`` if usable.

    ``invalid`` and ``unknown`` mirror the Phase 0.25 source status; anything
    else that fails the gate claimed ``valid`` but contradicts its own metadata.
    """
    if _correlation_is_usable_for_investigation(snapshot):
        return None
    if snapshot.correlation.status == "invalid":
        return "invalid"
    if snapshot.correlation.status == "unknown":
        return "unknown"
    return "inconsistent"


def _correlation_blocker_statement(blocker: str | None) -> str:
    """Stable, neutral sentence fragment describing why correlation blocks."""
    if blocker == "invalid":
        return (
            "incident/trigger/observation correlation is reported as invalid, "
            "so these metrics are not a valid before/after comparison"
        )
    if blocker == "unknown":
        return (
            "incident/trigger/observation correlation is unknown and cannot be "
            "validated, so these metrics are not a valid before/after comparison"
        )
    return (
        "incident/trigger/observation correlation metadata is internally "
        "inconsistent and is treated as not valid for investigation, so these "
        "metrics are not a valid before/after comparison"
    )


def _analyze_error_rate_pattern(
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    straddling: list[dict[str, Any]],
    anchor: datetime,
    *,
    telemetry_truncated: bool = False,
    correlation_usable: bool = True,
    correlation_blocker: str | None = None,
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

    # Fail-closed gate. A Phase 0.26 metric comparison may be classified only
    # when the Phase 0.25 correlation is effectively valid, telemetry is not
    # truncated, and the minimum before/after observations exist. The blockers
    # are independent, so every applicable reason is reported rather than
    # stopping at the first one (a correlation reason is never silently lost).
    blockers: list[str] = []
    if (
        len(before) < MIN_OBSERVATIONS_PER_SIDE
        or len(after) < MIN_OBSERVATIONS_PER_SIDE
    ):
        blockers.append(
            f"insufficient observations to evaluate the error-rate pattern: "
            f"{len(before)} before anchor, {len(after)} after anchor "
            f"(minimum {MIN_OBSERVATIONS_PER_SIDE} per side required)"
        )
    if telemetry_truncated:
        blockers.append(
            "telemetry was truncated by the requested limit, so the returned "
            "observations may not represent the complete before/after "
            "comparison set"
        )
    if not correlation_usable:
        blockers.append(_correlation_blocker_statement(correlation_blocker))

    if blockers:
        return Finding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=rule_version,
            status="insufficient_evidence",
            title="Error rate pattern cannot be evaluated",
            description=(
                "No error-rate direction is reported: "
                + "; ".join(blockers)
                + ". Partial medians below are descriptive measurements only "
                f"(before median {before_median}, after median {after_median}). "
                "first_seen_at is when the alert was ingested, not necessarily "
                "when the underlying condition began."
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
                *(reason[:1].upper() + reason[1:] for reason in blockers),
                "Measurements are descriptive values only, not an established trend",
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
    *,
    telemetry_truncated: bool = False,
    correlation_usable: bool = True,
    correlation_blocker: str | None = None,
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

    # Same fail-closed gate as the error-rate rule: correlation validity,
    # telemetry completeness, and sample sufficiency are independent blockers.
    blockers: list[str] = []
    if (
        len(before) < MIN_OBSERVATIONS_PER_SIDE
        or len(after) < MIN_OBSERVATIONS_PER_SIDE
    ):
        blockers.append(
            f"insufficient observations to evaluate the latency pattern: "
            f"{len(before)} before anchor, {len(after)} after anchor "
            f"(minimum {MIN_OBSERVATIONS_PER_SIDE} per side required)"
        )
    if telemetry_truncated:
        blockers.append(
            "telemetry was truncated by the requested limit, so the returned "
            "observations may not represent the complete before/after "
            "comparison set"
        )
    if not correlation_usable:
        blockers.append(_correlation_blocker_statement(correlation_blocker))

    if blockers:
        return Finding(
            finding_id=finding_id,
            rule_id=rule_id,
            rule_version=rule_version,
            status="insufficient_evidence",
            title="Latency pattern cannot be evaluated",
            description=(
                "No latency direction is reported: "
                + "; ".join(blockers)
                + ". Partial medians below are descriptive measurements only "
                f"(before median {before_median}, after median {after_median}). "
                "first_seen_at is when the alert was ingested, not necessarily "
                "when the underlying condition began."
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
                *(reason[:1].upper() + reason[1:] for reason in blockers),
                "Measurements are descriptive values only, not an established trend",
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

    contradictory = []

    # Joint references are the actual evidence references of the component
    # findings, deduplicated deterministically. Supporting roles are kept;
    # context-only references stay context and never support a direction.
    supporting = _dedupe_references(
        list(error_rate_finding.supporting_evidence)
        + list(latency_finding.supporting_evidence)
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
    elif error_direction == "stable" and latency_direction == "stable":
        direction = "stable"
        status = "observed"
        title = "Both error rate and latency stable"
        description = (
            "Both error rate and latency are stable around the alert. "
            "This is a descriptive observation, not a causal claim."
        )
    elif error_direction in ("increasing", "decreasing") and latency_direction in (
        "increasing",
        "decreasing",
    ):
        # Both directional but not equal here means opposite directions.
        direction = "unknown"
        status = "observed"
        title = "Error rate and latency moved in opposite directions"
        description = (
            f"Error rate {error_direction} while latency {latency_direction} after the alert. "
            "This is a descriptive observation, not a causal claim."
        )
    elif error_direction == "unknown" or latency_direction == "unknown":
        direction = "unknown"
        status = "observed"
        title = "Joint metric pattern cannot be stated"
        description = (
            f"Error rate: {error_direction}, Latency: {latency_direction}. "
            "A component direction is unknown, so no joint direction is stated. "
            "This is a descriptive observation, not a causal claim."
        )
    else:
        # Remaining pairs are mixed: one stable, one directional.
        direction = "unknown"
        status = "observed"
        title = "Mixed metric pattern"
        description = (
            f"Mixed pattern: error rate {error_direction} while latency "
            f"{latency_direction} after the alert; one metric is stable and "
            "the other is directional, so no single joint direction is stated. "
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


def _dedupe_references(refs: list[EvidenceReference]) -> list[EvidenceReference]:
    """Deduplicate evidence references deterministically, preserving order.

    Identity is the stable identifier pair plus role. A ``supporting``
    reference for an observation wins over a ``context`` reference for the
    same observation, so context-only evidence is never silently promoted
    to support, and support is never demoted to context.
    """
    seen: list[EvidenceReference] = []
    positions: dict[tuple[str | None, int | None], int] = {}
    for ref in refs:
        if ref.observation_id is None and ref.event_sequence is None:
            continue  # never emit an empty, unresolvable reference
        key = (ref.observation_id, ref.event_sequence)
        existing = positions.get(key)
        if existing is None:
            positions[key] = len(seen)
            seen.append(ref)
        elif seen[existing].role == "context" and ref.role == "supporting":
            seen[existing] = ref
    return seen


def _analyze_evidence_sufficiency(
    snapshot: IncidentEvidenceSnapshot,
    before: list[dict[str, Any]],
    after: list[dict[str, Any]],
    straddling: list[dict[str, Any]],
    *,
    correlation_usable: bool,
    correlation_blocker: str | None,
) -> tuple[DataSufficiency, list[str]]:
    """Analyze evidence sufficiency and identify gaps."""
    gaps = []

    # Check observation counts
    observations_before = len(before)
    observations_after = len(after)
    observations_straddling = len(straddling)

    # Truncation flags (kept separate: timeline incompleteness does not by
    # itself prove telemetry incompleteness).
    truncated = snapshot.telemetry.truncated
    timeline_truncated = snapshot.timeline.truncated

    sufficient = (
        observations_before >= MIN_OBSERVATIONS_PER_SIDE
        and observations_after >= MIN_OBSERVATIONS_PER_SIDE
        and not truncated
        and correlation_usable
    )

    # Check trigger observation
    trigger_present = snapshot.telemetry.trigger_observation is not None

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
    if timeline_truncated:
        gaps.append("Incident timeline truncated by limit")
    if correlation_blocker == "invalid":
        gaps.append(
            "Correlation invalid for investigation: incident/trigger/observation "
            "linkage is inconsistent, so metric comparisons are not classified"
        )
    elif correlation_blocker == "unknown":
        gaps.append(
            "Correlation unknown for investigation: incident/trigger/observation "
            "linkage could not be evaluated, so metric comparisons are not classified"
        )
    elif correlation_blocker is not None:
        gaps.append(
            "Correlation metadata is internally inconsistent and is not valid for "
            "investigation; metric comparisons are not classified"
        )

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
        timeline_truncated=timeline_truncated,
        correlation_valid_for_investigation=correlation_usable,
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

    Raises:
        UnsupportedEvidenceFormatVersion: before any interpretation, when
            ``snapshot.evidence_format_version`` is not exactly the supported
            ``EVIDENCE_FORMAT_VERSION`` (1). The version is never coerced,
            defaulted, or reinterpreted.
    """
    if snapshot.evidence_format_version != EVIDENCE_FORMAT_VERSION:
        raise UnsupportedEvidenceFormatVersion(
            f"unsupported evidence_format_version: {snapshot.evidence_format_version} "
            f"(supported: {EVIDENCE_FORMAT_VERSION})"
        )

    # Extract anchor and observations
    anchor = snapshot.incident.first_seen_at
    observations = [obs.model_dump() for obs in snapshot.telemetry.observations]

    # Classify observations
    before, after, straddling = _classify_observations(observations, anchor)

    # Analyze patterns. Telemetry truncation is threaded through so the
    # metric rules fail closed instead of classifying a possibly incomplete
    # subset; timeline truncation does not suppress telemetry-only rules.
    # Correlation validity is an independent gate: a Phase 0.25 snapshot whose
    # incident/trigger/observation linkage is invalid, unknown, or internally
    # inconsistent must not yield an apparently valid before/after conclusion.
    telemetry_truncated = snapshot.telemetry.truncated
    correlation_usable = _correlation_is_usable_for_investigation(snapshot)
    correlation_blocker = _correlation_blocker(snapshot)
    error_rate_finding = _analyze_error_rate_pattern(
        before,
        after,
        straddling,
        anchor,
        telemetry_truncated=telemetry_truncated,
        correlation_usable=correlation_usable,
        correlation_blocker=correlation_blocker,
    )
    latency_finding = _analyze_latency_pattern(
        before,
        after,
        straddling,
        anchor,
        telemetry_truncated=telemetry_truncated,
        correlation_usable=correlation_usable,
        correlation_blocker=correlation_blocker,
    )
    joint_finding = _analyze_joint_pattern(error_rate_finding, latency_finding)

    # Analyze evidence sufficiency
    sufficiency, evidence_gaps = _analyze_evidence_sufficiency(
        snapshot,
        before,
        after,
        straddling,
        correlation_usable=correlation_usable,
        correlation_blocker=correlation_blocker,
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

    if snapshot.telemetry.truncated:
        limitations.append(
            "Telemetry truncation prevents a complete before/after comparison; omitted observations cannot be proven irrelevant"
        )
    if snapshot.timeline.truncated:
        limitations.append(
            "Incident timeline is truncated; claims requiring a complete event history cannot be made"
        )

    # Add correlation-specific limitations. ``summary.correlation_status`` stays
    # faithful to the source snapshot; the effective gate is reported
    # separately and may be false even when the source claims ``valid``.
    if snapshot.correlation.status == "invalid":
        limitations.append("Correlation is invalid: linkage inconsistency detected")
    elif snapshot.correlation.status == "unknown":
        limitations.append("Correlation is unknown: cannot evaluate linkage from stored data")
    if correlation_blocker is not None:
        limitations.append(
            "Metric comparisons are not classified when incident/trigger/"
            "observation correlation cannot be validated"
        )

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


__all__ = [
    "investigate",
    "UnsupportedEvidenceFormatVersion",
    "_correlation_is_usable_for_investigation",
    "INVESTIGATION_FORMAT_VERSION",
    "MIN_OBSERVATIONS_PER_SIDE",
]
