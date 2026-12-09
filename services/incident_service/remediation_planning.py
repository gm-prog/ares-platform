"""Phase 0.27 bounded, non-executable remediation planning.

This module converts a validated Phase 0.26 investigation report into a small,
deterministic set of evidence-gathering and human-review steps. It never selects
a service-changing operation, emits commands, calls external systems, or writes
incident state.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from .schemas import (
    EVIDENCE_FORMAT_VERSION,
    INVESTIGATION_FORMAT_VERSION,
    DataSufficiency,
    InvestigationReport,
    RemediationPlan,
    RemediationPlanStep,
)

REMEDIATION_PLAN_FORMAT_VERSION = 1
MAX_PLAN_STEPS = 4


class UnsupportedInvestigationFormatVersion(ValueError):
    """The supplied investigation report uses an unsupported contract version."""


class UnsupportedEvidenceFormatVersionForPlanning(ValueError):
    """The supplied report is not bound to the supported evidence contract."""


class InvalidInvestigationReport(ValueError):
    """The supplied investigation report is incomplete or its hash is invalid."""


# These are the only evidence modalities that Phase 0.25 declares unavailable.
# Match their system-authored gap prefixes; never copy arbitrary gap text into
# the plan because alert and incident content is untrusted data.
_KNOWN_GAP_PREFIXES: tuple[str, ...] = (
    "Insufficient observations before anchor:",
    "Insufficient observations after anchor:",
    "Trigger observation not present in evidence",
    "Telemetry window truncated by limit",
    "Incident timeline truncated by limit",
    "Correlation invalid for investigation:",
    "Correlation unknown for investigation:",
    "Correlation metadata is internally inconsistent",
    "Logs unavailable:",
    "Traces unavailable:",
    "Service topology unavailable:",
    "Deployment history unavailable:",
    "Runbooks unavailable:",
)


_SOURCE_CATALOG: tuple[tuple[str, str, str], ...] = (
    (
        "logs",
        "Logs unavailable:",
        "Have the service owner obtain time-bounded application logs from the "
        "authoritative logging system. Preserve source identity and timestamps.",
    ),
    (
        "traces",
        "Traces unavailable:",
        "Confirm whether distributed traces exist in the authoritative tracing "
        "system. Use their native trace identifiers; never derive trace IDs from "
        "observation IDs.",
    ),
    (
        "service_topology",
        "Service topology unavailable:",
        "Obtain the affected service's dependency and ownership topology from its "
        "authoritative source of truth.",
    ),
    (
        "deployment_history",
        "Deployment history unavailable:",
        "Obtain the affected service's deployment and configuration-change history "
        "for the incident interval from its authoritative source.",
    ),
    (
        "runbooks",
        "Runbooks unavailable:",
        "Ask the service owner for the applicable, versioned operational runbook "
        "and confirm that it matches the deployed service.",
    ),
)


def _canonical_json(obj: dict[str, Any]) -> str:
    """Canonical JSON serialization: sorted keys and compact UTF-8 JSON."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _sha256(obj: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(obj).encode("utf-8")).hexdigest()


def _append_unique(items: list[str], value: str) -> None:
    if value not in items:
        items.append(value)


def _missing_sources(report: InvestigationReport) -> list[str]:
    gaps = [gap.casefold() for gap in report.evidence_gaps]
    return [
        source
        for source, prefix, _guidance in _SOURCE_CATALOG
        if any(gap.startswith(prefix.casefold()) for gap in gaps)
    ]


def _has_unrecognized_gaps(report: InvestigationReport) -> bool:
    """Fail closed when a newer or unexpected gap vocabulary appears."""
    return any(
        not any(
            gap.casefold().startswith(prefix.casefold())
            for prefix in _KNOWN_GAP_PREFIXES
        )
        for gap in report.evidence_gaps
    )


def _validate_investigation(report: InvestigationReport) -> None:
    if report.investigation_format_version != INVESTIGATION_FORMAT_VERSION:
        raise UnsupportedInvestigationFormatVersion(
            "unsupported investigation_format_version: "
            f"{report.investigation_format_version} "
            f"(supported: {INVESTIGATION_FORMAT_VERSION})"
        )
    if report.evidence_format_version != EVIDENCE_FORMAT_VERSION:
        raise UnsupportedEvidenceFormatVersionForPlanning(
            "unsupported evidence_format_version: "
            f"{report.evidence_format_version} (supported: {EVIDENCE_FORMAT_VERSION})"
        )
    if not report.investigation_sha256 or not report.evidence_sha256:
        raise InvalidInvestigationReport(
            "the investigation and evidence integrity identifiers are required"
        )
    if len(report.evidence_sha256) != 64 or any(
        character not in "0123456789abcdef"
        for character in report.evidence_sha256
    ):
        raise InvalidInvestigationReport(
            "evidence_sha256 must be a lowercase SHA-256 digest"
        )
    if report.summary.evidence_gaps != report.evidence_gaps:
        raise InvalidInvestigationReport(
            "investigation summary evidence gaps do not match the report"
        )

    report_body = report.model_dump(
        mode="json", exclude={"investigation_sha256"}
    )
    if _sha256(report_body) != report.investigation_sha256:
        raise InvalidInvestigationReport(
            "investigation_sha256 does not match the supplied report"
        )


def _blocking_reasons(
    report: InvestigationReport, missing_sources: list[str]
) -> list[str]:
    sufficiency: DataSufficiency = report.data_sufficiency
    reasons: list[str] = []

    if _has_unrecognized_gaps(report):
        _append_unique(
            reasons,
            "investigation contains unrecognized evidence gaps requiring manual classification",
        )

    if not sufficiency.sufficient_for_comparison:
        _append_unique(
            reasons,
            "before-and-after telemetry is insufficient for a complete comparison",
        )
    if not sufficiency.correlation_valid_for_investigation:
        _append_unique(
            reasons,
            "incident, trigger alert, and observation correlation is not validated",
        )
    if sufficiency.telemetry_truncated:
        _append_unique(reasons, "telemetry evidence is truncated")
    if sufficiency.timeline_truncated:
        _append_unique(reasons, "incident timeline evidence is truncated")

    for source in missing_sources:
        _append_unique(reasons, f"required evidence source is unavailable: {source}")

    for finding in report.findings:
        if finding.status == "insufficient_evidence":
            _append_unique(
                reasons, f"finding cannot be evaluated: {finding.finding_id}"
            )

    return reasons


def _collection_requirements(
    report: InvestigationReport,
    missing_sources: list[str],
) -> tuple[list[str], list[str]]:
    required: list[str] = []
    instructions: list[str] = []

    for source, _prefix, guidance in _SOURCE_CATALOG:
        if source in missing_sources:
            required.append(source)
            instructions.append(guidance)

    sufficiency = report.data_sufficiency
    if _has_unrecognized_gaps(report):
        required.append("classified_investigation_evidence_gaps")
        instructions.append(
            "Manually classify every unrecognized evidence-gap category using "
            "its authoritative source before relying on the investigation."
        )

    unresolved_findings = any(
        finding.status == "insufficient_evidence" for finding in report.findings
    )
    if not sufficiency.sufficient_for_comparison:
        required.append("complete_before_after_telemetry")
        instruction = (
            "Resolve the reported sample-count and evidence-completeness gates "
            "before relying on metric pattern findings."
        )
        if unresolved_findings:
            instruction += (
                " Also address every unresolved finding's documented evidence "
                "requirements before relying on that finding."
            )
        instructions.append(instruction)
    if not sufficiency.correlation_valid_for_investigation:
        required.append("verified_incident_alert_observation_linkage")
        instructions.append(
            "Verify incident, alert, and observation identifiers against "
            "authoritative records. Do not rewrite or repair ARES records here."
        )
    if sufficiency.timeline_truncated:
        required.append("complete_incident_event_history")
        instructions.append(
            "Obtain the complete event history from its authoritative source "
            "before making claims that depend on event ordering."
        )
    if unresolved_findings and sufficiency.sufficient_for_comparison:
        required.append("evidence_sufficient_for_unresolved_findings")
        instructions.append(
            "Keep unresolved findings classified as unknown until their "
            "documented evidence requirements are met."
        )

    # Stable deduplication protects the bounded response contract.
    required = list(dict.fromkeys(required))
    instructions = list(dict.fromkeys(instructions))
    return required, instructions


def plan_remediation(report: InvestigationReport) -> RemediationPlan:
    """Build a deterministic, non-executable plan from one exact investigation.

    A plan is blocked when its evidence gates are incomplete or any required
    modality is unavailable. Even when those gates pass, the only outcome is
    human review: no state-changing operation is ever authorized by this phase.
    """
    _validate_investigation(report)

    missing_sources = _missing_sources(report)
    blockers = _blocking_reasons(report, missing_sources)
    required_evidence, collection_instructions = _collection_requirements(
        report, missing_sources
    )
    status = "blocked" if blockers else "review_required"

    observed_finding_ids = [
        finding.finding_id
        for finding in report.findings
        if finding.status == "observed"
    ]

    steps = [
        RemediationPlanStep(
            step_id="preserve-evidence",
            kind="preserve_evidence",
            title="Preserve the evidence references",
            rationale=(
                "Any later human decision must remain traceable to the exact "
                "evidence and investigation considered here."
            ),
            instructions=[
                "Record the incident ID, evidence_sha256, and "
                "investigation_sha256 with the review record.",
                "Keep the underlying evidence and incident history unchanged.",
            ],
            required_evidence=["evidence_sha256", "investigation_sha256"],
            supporting_finding_ids=[],
            human_approval_required=True,
            execution_allowed=False,
        )
    ]

    if required_evidence:
        steps.append(
            RemediationPlanStep(
                step_id="collect-prerequisite-evidence",
                kind="collect_evidence",
                title="Collect the missing prerequisites",
                rationale=(
                    "The current report has evidence gaps that prevent a "
                    "defensible service-change proposal."
                ),
                instructions=collection_instructions,
                required_evidence=required_evidence,
                supporting_finding_ids=[],
                human_approval_required=True,
                execution_allowed=False,
            )
        )

    steps.append(
        RemediationPlanStep(
            step_id="human-review",
            kind="human_review",
            title="Require an accountable service-owner review",
            rationale=(
                "Observed metric patterns are descriptive signals, not a "
                "verified root cause or an authorization to change a service."
            ),
            instructions=[
                "Review each finding using its cited evidence; retain "
                "insufficient or contradictory findings as unresolved.",
                "Before proposing a specific change, document an independently "
                "supported cause, scope, impact, preconditions, rollback approach, "
                "and observable verification criteria.",
            ],
            required_evidence=[
                "independently_supported_cause",
                "change_scope_and_impact",
                "preconditions_and_rollback_approach",
                "observable_verification_criteria",
            ],
            supporting_finding_ids=observed_finding_ids,
            human_approval_required=True,
            execution_allowed=False,
        )
    )

    steps.append(
        RemediationPlanStep(
            step_id="hold-state-changes",
            kind="hold",
            title="Keep service and incident state unchanged",
            rationale=(
                "Phase 0.27 is a planning boundary, not an execution or "
                "authorization boundary."
            ),
            instructions=[
                "Do not restart, roll back, scale, reconfigure, or otherwise "
                "change the service based on this plan.",
                "Do not change incident status, alerts, observations, deployments, "
                "databases, or infrastructure through this endpoint.",
                "Any later state-changing work requires a separate, explicitly "
                "approved and independently reviewed process.",
            ],
            required_evidence=["separate_human_approval"],
            supporting_finding_ids=[],
            human_approval_required=True,
            execution_allowed=False,
        )
    )

    summary = (
        "Remediation planning is blocked by incomplete or unavailable evidence. "
        "Collect the listed prerequisites and obtain human review; this plan "
        "authorizes no state changes."
        if status == "blocked"
        else
        "The declared evidence gates pass, but a specific change still requires "
        "accountable human review; this plan authorizes no state changes."
    )
    limitations = [
        "Metric findings are descriptive and do not establish root cause or causation.",
        "Unavailable evidence is listed as a prerequisite and is never fabricated.",
        "Every step is manual and requires human approval.",
        "No command, API call, executor, rollback, or state-changing operation is produced.",
        "remediation_authorized and execution_allowed are always false in Phase 0.27.",
        "remediation_plan_sha256 is an integrity identifier, not an authenticity signature.",
    ]

    body = {
        "remediation_plan_format_version": REMEDIATION_PLAN_FORMAT_VERSION,
        "incident_id": report.incident_id,
        "evidence_format_version": report.evidence_format_version,
        "evidence_sha256": report.evidence_sha256,
        "investigation_format_version": report.investigation_format_version,
        "investigation_sha256": report.investigation_sha256,
        "status": status,
        "summary": summary,
        "blocking_reasons": blockers,
        "missing_evidence_sources": missing_sources,
        "remediation_authorized": False,
        "execution_allowed": False,
        "steps": [step.model_dump(mode="json") for step in steps],
        "limitations": limitations,
    }
    plan_hash = _sha256(body)
    return RemediationPlan(
        **body,
        remediation_plan_sha256=plan_hash,
    )


__all__ = [
    "plan_remediation",
    "UnsupportedInvestigationFormatVersion",
    "UnsupportedEvidenceFormatVersionForPlanning",
    "InvalidInvestigationReport",
    "REMEDIATION_PLAN_FORMAT_VERSION",
    "MAX_PLAN_STEPS",
]
