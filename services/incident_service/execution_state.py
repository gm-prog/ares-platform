"""Phase 0.28.1 pure state-transition rules.

No I/O, no clock, no persistence, no side effects. Every function either returns
``None`` or raises :class:`InvalidStateTransition`; callers decide whether to
persist the validated next state.

Three separate models are validated independently:

* proposal lifecycle (``PROPOSED`` ... ``CANCELLED``);
* execution phase plus its one immutable terminal outcome;
* reconciliation lifecycle plus its separately stored resolution.

Cross-record invariants (attempt markers, verification references, cancellation
and attempt exclusion, reserved execution IDs) live here too, so the rules can
be tested without a database or a coordinator.
"""

from __future__ import annotations

from .execution_contracts import (
    EXECUTION_CONTRACT_VERSION,
    ExecutionOutcome,
    ExecutionPhase,
    OperationApproval,
    OperationProposal,
    ProposalStatus,
    ReconciliationPhase,
    ReconciliationResolution,
    VerificationClassification,
)

#: Complete proposal lifecycle table. Anything absent is rejected.
PROPOSAL_TRANSITIONS: tuple[tuple[str, str], ...] = (
    ("PROPOSED", "AWAITING_APPROVAL"),
    ("PROPOSED", "BLOCKED"),
    ("PROPOSED", "CANCELLED"),
    ("AWAITING_APPROVAL", "APPROVED"),
    ("AWAITING_APPROVAL", "BLOCKED"),
    ("AWAITING_APPROVAL", "CANCELLED"),
)

PROPOSAL_STATUSES: tuple[str, ...] = (
    "PROPOSED",
    "AWAITING_APPROVAL",
    "APPROVED",
    "BLOCKED",
    "CANCELLED",
)
TERMINAL_PROPOSAL_STATUSES: tuple[str, ...] = (
    "APPROVED",
    "BLOCKED",
    "CANCELLED",
)

EXECUTION_PHASES: tuple[str, ...] = (
    "PREFLIGHT",
    "EXECUTING",
    "VERIFYING",
    "TERMINAL",
)
EXECUTION_OUTCOMES: tuple[str, ...] = (
    "SUCCEEDED",
    "FAILED",
    "PARTIAL",
    "BLOCKED",
    "CANCELLED",
    "UNKNOWN",
)
#: Outcomes only possible while no attempt marker exists.
PRE_ATTEMPT_TERMINAL_OUTCOMES: tuple[str, ...] = ("BLOCKED", "CANCELLED")
#: Outcomes that must retain an independent verification reference.
VERIFICATION_REQUIRED_OUTCOMES: tuple[str, ...] = (
    "SUCCEEDED",
    "FAILED",
    "PARTIAL",
)

RECONCILIATION_TRANSITIONS: tuple[tuple[str, str], ...] = (
    ("PENDING", "IN_PROGRESS"),
    ("PENDING", "COMPLETED"),
    ("IN_PROGRESS", "COMPLETED"),
)
RECONCILIATION_PHASES: tuple[str, ...] = ("PENDING", "IN_PROGRESS", "COMPLETED")
RECONCILIATION_RESOLUTIONS: tuple[str, ...] = (
    "APPLIED",
    "NOT_APPLIED",
    "PARTIAL",
    "INCONCLUSIVE",
)

#: Documented reason code for a policy-version change: no compatibility map.
POLICY_VERSION_MISMATCH_CODE = "POLICY_VERSION_MISMATCH"


class InvalidStateTransition(ValueError):
    """A transition violates the explicit state model.

    The message is bounded and stable; it contains contract state names, never
    arbitrary runtime values.
    """

    def __init__(
        self,
        model: str,
        source: str,
        target: str,
        reason: str,
    ) -> None:
        self.model = model
        self.source = source
        self.target = target
        self.reason = reason
        super().__init__(f"{model}: {source} -> {target} is not permitted: {reason}")


def _check_state_name(value: str, allowed: tuple[str, ...], model: str) -> None:
    if value not in allowed:
        raise InvalidStateTransition(
            model, str(value), str(value), f"unknown {model} state"
        )


def validate_proposal_transition(
    *, status_before: str, status_after: str
) -> None:
    """Validate one proposal lifecycle step; terminal statuses never move."""
    _check_state_name(status_before, PROPOSAL_STATUSES, "proposal")
    _check_state_name(status_after, PROPOSAL_STATUSES, "proposal")
    if status_before in TERMINAL_PROPOSAL_STATUSES:
        raise InvalidStateTransition(
            "proposal", status_before, status_after, "terminal status is immutable"
        )
    if status_before == status_after:
        raise InvalidStateTransition(
            "proposal", status_before, status_after, "no-op transition"
        )
    if (status_before, status_after) not in PROPOSAL_TRANSITIONS:
        raise InvalidStateTransition(
            "proposal", status_before, status_after, "transition is not allowed"
        )


def validate_execution_transition(
    *,
    phase_before: str,
    phase_after: str,
    outcome_after: str | None = None,
    attempt_marker_exists: bool,
    verification_reference_present: bool,
) -> None:
    """Validate one execution step against the attempt-marker boundary.

    There is deliberately no PREFLIGHT -> FAILED or EXECUTING -> FAILED path.
    Once an attempt marker exists, every result must pass through independent
    verification (SUCCEEDED/FAILED/PARTIAL) or become UNKNOWN.
    """
    _check_state_name(phase_before, EXECUTION_PHASES, "execution phase")
    _check_state_name(phase_after, EXECUTION_PHASES, "execution phase")
    if outcome_after is not None:
        _check_state_name(outcome_after, EXECUTION_OUTCOMES, "execution outcome")

    if phase_before == "TERMINAL":
        raise InvalidStateTransition(
            "execution",
            phase_before,
            phase_after,
            "terminal execution phase is immutable",
        )
    if phase_before == phase_after:
        raise InvalidStateTransition(
            "execution", phase_before, phase_after, "no-op transition"
        )

    if phase_after != "TERMINAL":
        if outcome_after is not None:
            raise InvalidStateTransition(
                "execution",
                phase_before,
                phase_after,
                "an outcome exists only when entering TERMINAL",
            )
        if (phase_before, phase_after) == ("PREFLIGHT", "EXECUTING"):
            if not attempt_marker_exists:
                raise InvalidStateTransition(
                    "execution",
                    phase_before,
                    phase_after,
                    "the final transaction must commit an attempt marker",
                )
            return
        if (phase_before, phase_after) == ("EXECUTING", "VERIFYING"):
            if not attempt_marker_exists:
                raise InvalidStateTransition(
                    "execution",
                    phase_before,
                    phase_after,
                    "verification requires a committed attempt marker",
                )
            return
        raise InvalidStateTransition(
            "execution", phase_before, phase_after, "transition is not allowed"
        )

    if outcome_after is None:
        raise InvalidStateTransition(
            "execution", phase_before, phase_after, "TERMINAL requires an outcome"
        )
    if outcome_after in PRE_ATTEMPT_TERMINAL_OUTCOMES:
        if attempt_marker_exists:
            raise InvalidStateTransition(
                "execution",
                phase_before,
                outcome_after,
                "BLOCKED/CANCELLED is only possible before an attempt marker",
            )
        if verification_reference_present:
            raise InvalidStateTransition(
                "execution",
                phase_before,
                outcome_after,
                "BLOCKED/CANCELLED cannot carry a verification reference",
            )
    if outcome_after == "UNKNOWN" and not attempt_marker_exists:
        raise InvalidStateTransition(
            "execution",
            phase_before,
            outcome_after,
            "UNKNOWN requires a committed attempt marker",
        )
    if (
        outcome_after in VERIFICATION_REQUIRED_OUTCOMES
        and not verification_reference_present
    ):
        raise InvalidStateTransition(
            "execution",
            phase_before,
            outcome_after,
            f"{outcome_after} requires an independent verification reference",
        )

    if phase_before == "PREFLIGHT":
        if outcome_after not in PRE_ATTEMPT_TERMINAL_OUTCOMES:
            raise InvalidStateTransition(
                "execution",
                phase_before,
                outcome_after,
                "PREFLIGHT may only terminate BLOCKED or CANCELLED",
            )
        return
    if phase_before == "EXECUTING":
        if outcome_after != "UNKNOWN":
            raise InvalidStateTransition(
                "execution",
                phase_before,
                outcome_after,
                "EXECUTING may only terminate UNKNOWN; FAILED is not reachable",
            )
        return
    # phase_before == "VERIFYING"
    if outcome_after in PRE_ATTEMPT_TERMINAL_OUTCOMES:
        raise InvalidStateTransition(
            "execution",
            phase_before,
            outcome_after,
            "verification cannot produce BLOCKED or CANCELLED",
        )
    if not attempt_marker_exists:
        raise InvalidStateTransition(
            "execution",
            phase_before,
            outcome_after,
            "verification requires a committed attempt marker",
        )


def validate_reconciliation_transition(
    *, phase_before: str, phase_after: str
) -> None:
    """Validate the reconciliation lifecycle, which never returns to execution."""
    _check_state_name(phase_before, RECONCILIATION_PHASES, "reconciliation")
    _check_state_name(phase_after, RECONCILIATION_PHASES, "reconciliation")
    if phase_before == "COMPLETED":
        raise InvalidStateTransition(
            "reconciliation",
            phase_before,
            phase_after,
            "completed reconciliation is immutable",
        )
    if phase_before == phase_after:
        raise InvalidStateTransition(
            "reconciliation", phase_before, phase_after, "no-op transition"
        )
    if (phase_before, phase_after) not in RECONCILIATION_TRANSITIONS:
        raise InvalidStateTransition(
            "reconciliation",
            phase_before,
            phase_after,
            "transition is not allowed",
        )


def validate_reconciliation_resolution(
    *,
    original_execution_outcome: str,
    reconciliation_phase: str,
    resolution: str,
) -> None:
    """A resolution exists only for a COMPLETED UNKNOWN reconciliation."""
    if original_execution_outcome != "UNKNOWN":
        raise InvalidStateTransition(
            "reconciliation",
            str(original_execution_outcome),
            str(resolution),
            "only an UNKNOWN execution outcome may be reconciled",
        )
    if reconciliation_phase != "COMPLETED":
        raise InvalidStateTransition(
            "reconciliation",
            reconciliation_phase,
            str(resolution),
            "resolution is recorded only when the lifecycle is COMPLETED",
        )
    if resolution not in RECONCILIATION_RESOLUTIONS:
        raise InvalidStateTransition(
            "reconciliation",
            reconciliation_phase,
            str(resolution),
            "unknown reconciliation resolution",
        )


def validate_reconciliation_outcome_isolation(
    *, original_outcome: str, proposed_outcome: str
) -> None:
    """Reconciliation may observe; it may never rewrite the execution outcome."""
    if original_outcome != "UNKNOWN":
        raise InvalidStateTransition(
            "reconciliation",
            str(original_outcome),
            str(proposed_outcome),
            "only an UNKNOWN execution outcome may be reconciled",
        )
    if proposed_outcome != original_outcome:
        raise InvalidStateTransition(
            "reconciliation",
            str(original_outcome),
            str(proposed_outcome),
            "reconciliation cannot rewrite the original execution outcome",
        )


def validate_terminal_outcome_immutable(
    *, current_outcome: str | None, proposed_outcome: str | None
) -> None:
    """A terminal outcome is set once and never replaced."""
    if current_outcome is not None and proposed_outcome != current_outcome:
        raise InvalidStateTransition(
            "execution",
            str(current_outcome),
            str(proposed_outcome),
            "the terminal outcome is immutable",
        )


def validate_cancellation_allowed(*, attempt_marker_exists: bool) -> None:
    """Cancellation and attempt creation are mutually exclusive."""
    if attempt_marker_exists:
        raise InvalidStateTransition(
            "execution",
            "EXECUTING",
            "CANCELLED",
            "cancellation is denied once an attempt marker exists",
        )


def validate_attempt_creation_allowed(*, cancellation_committed: bool) -> None:
    """An attempt marker cannot be created after a committed cancellation."""
    if cancellation_committed:
        raise InvalidStateTransition(
            "execution",
            "CANCELLED",
            "EXECUTING",
            "the execution is already cancelled",
        )


def validate_approval_binds_proposal(
    *, approval: OperationApproval, proposal: OperationProposal
) -> None:
    """An approval must bind the exact proposal and operation-defining fields.

    The proposal hash covers the whole intent, and these explicit comparisons
    keep the stored approval queryable and independently checkable.
    """
    intent = proposal.intent
    checks = (
        ("proposal_id", approval.proposal_id == proposal.proposal_id),
        (
            "proposal_sha256",
            approval.proposal_sha256 == proposal.proposal_sha256,
        ),
        ("operation_id", approval.operation_id == intent.operation_id),
        (
            "operation_version",
            approval.operation_version == intent.operation_version,
        ),
        (
            "parameters_sha256",
            approval.parameters_sha256 == intent.parameters_sha256,
        ),
        ("target", approval.target == intent.target),
        (
            "verifier_strategy_id",
            approval.verifier_strategy_id == intent.verifier_strategy_id,
        ),
        (
            "verifier_strategy_version",
            approval.verifier_strategy_version == intent.verifier_strategy_version,
        ),
        ("policy_version", approval.policy_version == intent.policy_version),
        ("max_attempts", approval.max_attempts == intent.max_attempts),
        (
            "execution_profile",
            approval.execution_profile == intent.execution_profile,
        ),
    )
    mismatches = [name for name, matches in checks if not matches]
    if mismatches:
        raise InvalidStateTransition(
            "approval",
            approval.approval_id,
            proposal.proposal_id,
            "binding mismatch: " + ", ".join(mismatches),
        )


def validate_reserved_execution_binding(
    *, reserved_execution_id: str, execution_id: str
) -> None:
    """One approval reserves exactly one execution ID, immutably."""
    if not reserved_execution_id or not execution_id:
        raise InvalidStateTransition(
            "approval",
            str(reserved_execution_id),
            str(execution_id),
            "reserved and requested execution IDs are required",
        )
    if reserved_execution_id != execution_id:
        raise InvalidStateTransition(
            "approval",
            str(reserved_execution_id),
            str(execution_id),
            "the execution must use the ID reserved by the approval",
        )


def proposal_transition_table() -> list[dict[str, str]]:
    """Machine-readable proposal lifecycle for tests and documentation."""
    return [
        {"from": source, "to": target}
        for source, target in PROPOSAL_TRANSITIONS
    ]


def reconciliation_transition_table() -> list[dict[str, str]]:
    """Machine-readable reconciliation lifecycle."""
    return [
        {"from": source, "to": target}
        for source, target in RECONCILIATION_TRANSITIONS
    ]


def execution_transition_rules() -> list[dict[str, object]]:
    """Machine-readable execution rules, including the explicit non-paths."""
    return [
        {
            "from": "PREFLIGHT",
            "to": "EXECUTING",
            "requires": ("committed_attempt_marker",),
        },
        {
            "from": "PREFLIGHT",
            "to": "TERMINAL",
            "outcomes": ("BLOCKED", "CANCELLED"),
            "requires": ("no_attempt_marker",),
        },
        {
            "from": "EXECUTING",
            "to": "VERIFYING",
            "requires": ("committed_attempt_marker",),
        },
        {
            "from": "EXECUTING",
            "to": "TERMINAL",
            "outcomes": ("UNKNOWN",),
            "requires": ("committed_attempt_marker",),
        },
        {
            "from": "VERIFYING",
            "to": "TERMINAL",
            "outcomes": ("SUCCEEDED", "FAILED", "PARTIAL", "UNKNOWN"),
            "requires": ("committed_attempt_marker",),
        },
        {
            "from": "PREFLIGHT",
            "to": "TERMINAL",
            "outcomes": ("FAILED",),
            "forbidden": True,
        },
        {
            "from": "EXECUTING",
            "to": "TERMINAL",
            "outcomes": ("FAILED",),
            "forbidden": True,
        },
    ]


__all__ = [
    "EXECUTION_CONTRACT_VERSION",
    "EXECUTION_OUTCOMES",
    "EXECUTION_PHASES",
    "ExecutionOutcome",
    "ExecutionPhase",
    "InvalidStateTransition",
    "POLICY_VERSION_MISMATCH_CODE",
    "PRE_ATTEMPT_TERMINAL_OUTCOMES",
    "PROPOSAL_STATUSES",
    "PROPOSAL_TRANSITIONS",
    "ProposalStatus",
    "RECONCILIATION_PHASES",
    "RECONCILIATION_RESOLUTIONS",
    "RECONCILIATION_TRANSITIONS",
    "ReconciliationPhase",
    "ReconciliationResolution",
    "TERMINAL_PROPOSAL_STATUSES",
    "VERIFICATION_REQUIRED_OUTCOMES",
    "VerificationClassification",
    "execution_transition_rules",
    "proposal_transition_table",
    "reconciliation_transition_table",
    "validate_approval_binds_proposal",
    "validate_attempt_creation_allowed",
    "validate_cancellation_allowed",
    "validate_execution_transition",
    "validate_proposal_transition",
    "validate_reconciliation_outcome_isolation",
    "validate_reconciliation_resolution",
    "validate_reconciliation_transition",
    "validate_reserved_execution_binding",
    "validate_terminal_outcome_immutable",
]
