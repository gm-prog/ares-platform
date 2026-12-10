"""Exhaustive transition tests for the three Phase 0.28.1 state models.

Every expected transition set and state name here is written out literally from
the documented Phase 0.28.1 state machine. The implementation's transition
tables are never imported or used as the oracle: a wrong implementation table
must fail these tests, so the two must agree independently.
"""

from __future__ import annotations

from itertools import product

import pytest

from services.incident_service import execution_state as state
from services.incident_service.execution_state import (
    InvalidStateTransition,
    validate_attempt_creation_allowed,
    validate_cancellation_allowed,
    validate_execution_transition,
    validate_proposal_transition,
    validate_reconciliation_outcome_isolation,
    validate_reconciliation_resolution,
    validate_reconciliation_transition,
    validate_reserved_execution_binding,
    validate_terminal_outcome_immutable,
)

# ---------------------------------------------------------------------------
# Independent oracles, transcribed from the documented state machine
# ---------------------------------------------------------------------------

KNOWN_PROPOSAL_STATUSES: tuple[str, ...] = (
    "PROPOSED",
    "AWAITING_APPROVAL",
    "APPROVED",
    "BLOCKED",
    "CANCELLED",
)

EXPECTED_PROPOSAL_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("PROPOSED", "AWAITING_APPROVAL"),
        ("PROPOSED", "BLOCKED"),
        ("PROPOSED", "CANCELLED"),
        ("AWAITING_APPROVAL", "APPROVED"),
        ("AWAITING_APPROVAL", "BLOCKED"),
        ("AWAITING_APPROVAL", "CANCELLED"),
    }
)

KNOWN_EXECUTION_PHASES: tuple[str, ...] = (
    "PREFLIGHT",
    "EXECUTING",
    "VERIFYING",
    "TERMINAL",
)
KNOWN_EXECUTION_OUTCOMES: tuple[str, ...] = (
    "SUCCEEDED",
    "FAILED",
    "PARTIAL",
    "BLOCKED",
    "CANCELLED",
    "UNKNOWN",
)

KNOWN_RECONCILIATION_PHASES: tuple[str, ...] = (
    "PENDING",
    "IN_PROGRESS",
    "COMPLETED",
)
EXPECTED_RECONCILIATION_TRANSITIONS: frozenset[tuple[str, str]] = frozenset(
    {
        ("PENDING", "IN_PROGRESS"),
        ("PENDING", "COMPLETED"),
        ("IN_PROGRESS", "COMPLETED"),
    }
)
KNOWN_RECONCILIATION_RESOLUTIONS: tuple[str, ...] = (
    "APPLIED",
    "NOT_APPLIED",
    "PARTIAL",
    "INCONCLUSIVE",
)

BLOCKING_OUTCOMES = {"BLOCKED", "CANCELLED"}
VERIFIED_OUTCOMES = {"SUCCEEDED", "FAILED", "PARTIAL"}


def expected_proposal_step(before: str, after: str) -> bool:
    return (before, after) in EXPECTED_PROPOSAL_TRANSITIONS


def expected_execution_step(
    before: str,
    after: str,
    outcome: str | None,
    attempt_marker_exists: bool,
    verification_reference_present: bool,
) -> bool:
    if before == "TERMINAL" or before == after:
        return False
    if after != "TERMINAL":
        if outcome is not None:
            return False
        if (before, after) == ("PREFLIGHT", "EXECUTING"):
            return attempt_marker_exists
        if (before, after) == ("EXECUTING", "VERIFYING"):
            return attempt_marker_exists
        return False
    if outcome is None:
        return False
    if outcome in BLOCKING_OUTCOMES and (
        attempt_marker_exists or verification_reference_present
    ):
        return False
    if outcome == "UNKNOWN" and not attempt_marker_exists:
        return False
    if outcome in VERIFIED_OUTCOMES and not verification_reference_present:
        return False
    if before == "PREFLIGHT":
        return outcome in BLOCKING_OUTCOMES
    if before == "EXECUTING":
        return outcome == "UNKNOWN"
    if before == "VERIFYING":
        return attempt_marker_exists and outcome not in BLOCKING_OUTCOMES
    return False


def expected_reconciliation_step(before: str, after: str) -> bool:
    return (before, after) in EXPECTED_RECONCILIATION_TRANSITIONS


# ---------------------------------------------------------------------------
# Public state names may be checked, but never as the transition oracle
# ---------------------------------------------------------------------------


def test_public_state_name_constants_match_the_documented_vocabulary() -> None:
    assert tuple(state.PROPOSAL_STATUSES) == KNOWN_PROPOSAL_STATUSES
    assert tuple(state.EXECUTION_PHASES) == KNOWN_EXECUTION_PHASES
    assert tuple(state.EXECUTION_OUTCOMES) == KNOWN_EXECUTION_OUTCOMES
    assert tuple(state.RECONCILIATION_PHASES) == KNOWN_RECONCILIATION_PHASES
    assert (
        tuple(state.RECONCILIATION_RESOLUTIONS)
        == KNOWN_RECONCILIATION_RESOLUTIONS
    )


@pytest.mark.parametrize(
    ("before", "after"),
    list(product(KNOWN_PROPOSAL_STATUSES, KNOWN_PROPOSAL_STATUSES)),
)
def test_proposal_transition_matrix_is_exhaustive(before: str, after: str) -> None:
    if expected_proposal_step(before, after):
        validate_proposal_transition(status_before=before, status_after=after)
    else:
        with pytest.raises(InvalidStateTransition):
            validate_proposal_transition(
                status_before=before, status_after=after
            )


def test_proposal_terminal_statuses_never_move_again() -> None:
    for terminal in ("APPROVED", "BLOCKED", "CANCELLED"):
        for after in KNOWN_PROPOSAL_STATUSES:
            with pytest.raises(InvalidStateTransition):
                validate_proposal_transition(
                    status_before=terminal, status_after=after
                )


@pytest.mark.parametrize(
    ("before", "after", "outcome", "attempt", "reference"),
    list(
        product(
            KNOWN_EXECUTION_PHASES,
            KNOWN_EXECUTION_PHASES,
            [None, *KNOWN_EXECUTION_OUTCOMES],
            [False, True],
            [False, True],
        )
    ),
)
def test_execution_transition_matrix_is_exhaustive(
    before: str,
    after: str,
    outcome: str | None,
    attempt: bool,
    reference: bool,
) -> None:
    allowed = expected_execution_step(before, after, outcome, attempt, reference)
    if allowed:
        validate_execution_transition(
            phase_before=before,
            phase_after=after,
            outcome_after=outcome,
            attempt_marker_exists=attempt,
            verification_reference_present=reference,
        )
    else:
        with pytest.raises(InvalidStateTransition):
            validate_execution_transition(
                phase_before=before,
                phase_after=after,
                outcome_after=outcome,
                attempt_marker_exists=attempt,
                verification_reference_present=reference,
            )


@pytest.mark.parametrize("attempt", [False, True])
@pytest.mark.parametrize("reference", [False, True])
def test_preflight_can_never_transition_to_failed(
    attempt: bool, reference: bool
) -> None:
    with pytest.raises(InvalidStateTransition):
        validate_execution_transition(
            phase_before="PREFLIGHT",
            phase_after="TERMINAL",
            outcome_after="FAILED",
            attempt_marker_exists=attempt,
            verification_reference_present=reference,
        )


@pytest.mark.parametrize("reference", [False, True])
def test_executing_can_never_transition_to_failed(reference: bool) -> None:
    with pytest.raises(InvalidStateTransition):
        validate_execution_transition(
            phase_before="EXECUTING",
            phase_after="TERMINAL",
            outcome_after="FAILED",
            attempt_marker_exists=True,
            verification_reference_present=reference,
        )


def test_blocked_and_cancelled_are_pre_attempt_only() -> None:
    for outcome in ("BLOCKED", "CANCELLED"):
        validate_execution_transition(
            phase_before="PREFLIGHT",
            phase_after="TERMINAL",
            outcome_after=outcome,
            attempt_marker_exists=False,
            verification_reference_present=False,
        )
        with pytest.raises(InvalidStateTransition):
            validate_execution_transition(
                phase_before="PREFLIGHT",
                phase_after="TERMINAL",
                outcome_after=outcome,
                attempt_marker_exists=True,
                verification_reference_present=False,
            )
        with pytest.raises(InvalidStateTransition):
            validate_execution_transition(
                phase_before="PREFLIGHT",
                phase_after="TERMINAL",
                outcome_after=outcome,
                attempt_marker_exists=False,
                verification_reference_present=True,
            )


def test_every_committed_attempt_goes_through_verification_or_unknown() -> None:
    # From EXECUTING only VERIFYING is reachable, or a terminal UNKNOWN.
    allowed_pairs = {
        (after, outcome)
        for after in KNOWN_EXECUTION_PHASES
        for outcome in [None, *KNOWN_EXECUTION_OUTCOMES]
        if expected_execution_step("EXECUTING", after, outcome, True, True)
    }
    assert allowed_pairs == {("VERIFYING", None), ("TERMINAL", "UNKNOWN")}
    # VERIFYING can classify only from independent observations.
    for outcome in KNOWN_EXECUTION_OUTCOMES:
        allowed = expected_execution_step(
            "VERIFYING", "TERMINAL", outcome, True, True
        )
        assert allowed == (outcome in VERIFIED_OUTCOMES | {"UNKNOWN"})


def test_verification_outcomes_require_a_reference() -> None:
    for outcome in ("SUCCEEDED", "FAILED", "PARTIAL"):
        with pytest.raises(InvalidStateTransition):
            validate_execution_transition(
                phase_before="VERIFYING",
                phase_after="TERMINAL",
                outcome_after=outcome,
                attempt_marker_exists=True,
                verification_reference_present=False,
            )


def test_unknown_requires_an_attempt_marker() -> None:
    with pytest.raises(InvalidStateTransition):
        validate_execution_transition(
            phase_before="PREFLIGHT",
            phase_after="TERMINAL",
            outcome_after="UNKNOWN",
            attempt_marker_exists=False,
            verification_reference_present=False,
        )
    validate_execution_transition(
        phase_before="EXECUTING",
        phase_after="TERMINAL",
        outcome_after="UNKNOWN",
        attempt_marker_exists=True,
        verification_reference_present=False,
    )


def test_terminal_phase_and_outcome_are_immutable() -> None:
    for after in KNOWN_EXECUTION_PHASES:
        for outcome in (None, "UNKNOWN", "SUCCEEDED"):
            with pytest.raises(InvalidStateTransition):
                validate_execution_transition(
                    phase_before="TERMINAL",
                    phase_after=after,
                    outcome_after=outcome,
                    attempt_marker_exists=True,
                    verification_reference_present=True,
                )
    validate_terminal_outcome_immutable(
        current_outcome="UNKNOWN", proposed_outcome="UNKNOWN"
    )
    with pytest.raises(InvalidStateTransition):
        validate_terminal_outcome_immutable(
            current_outcome="UNKNOWN", proposed_outcome="SUCCEEDED"
        )
    validate_terminal_outcome_immutable(
        current_outcome=None, proposed_outcome="SUCCEEDED"
    )


@pytest.mark.parametrize(
    ("before", "after"),
    list(
        product(KNOWN_RECONCILIATION_PHASES, KNOWN_RECONCILIATION_PHASES)
    ),
)
def test_reconciliation_transition_matrix_is_exhaustive(
    before: str, after: str
) -> None:
    if expected_reconciliation_step(before, after):
        validate_reconciliation_transition(
            phase_before=before, phase_after=after
        )
    else:
        with pytest.raises(InvalidStateTransition):
            validate_reconciliation_transition(
                phase_before=before, phase_after=after
            )


@pytest.mark.parametrize(
    "resolution", [*KNOWN_RECONCILIATION_RESOLUTIONS, "SUCCEEDED", ""]
)
@pytest.mark.parametrize(
    ("original", "phase"),
    [
        ("UNKNOWN", "COMPLETED"),
        ("UNKNOWN", "PENDING"),
        ("UNKNOWN", "IN_PROGRESS"),
        ("SUCCEEDED", "COMPLETED"),
        ("FAILED", "COMPLETED"),
        ("BLOCKED", "COMPLETED"),
        ("CANCELLED", "COMPLETED"),
    ],
)
def test_reconciliation_resolution_matrix(
    resolution: str, original: str, phase: str
) -> None:
    allowed = (
        original == "UNKNOWN"
        and phase == "COMPLETED"
        and resolution in KNOWN_RECONCILIATION_RESOLUTIONS
    )
    if allowed:
        validate_reconciliation_resolution(
            original_execution_outcome=original,
            reconciliation_phase=phase,
            resolution=resolution,
        )
    else:
        with pytest.raises(InvalidStateTransition):
            validate_reconciliation_resolution(
                original_execution_outcome=original,
                reconciliation_phase=phase,
                resolution=resolution,
            )


def test_reconciliation_cannot_rewrite_the_original_outcome() -> None:
    validate_reconciliation_outcome_isolation(
        original_outcome="UNKNOWN", proposed_outcome="UNKNOWN"
    )
    for proposed in ("SUCCEEDED", "FAILED", "PARTIAL", "BLOCKED", "CANCELLED"):
        with pytest.raises(InvalidStateTransition):
            validate_reconciliation_outcome_isolation(
                original_outcome="UNKNOWN", proposed_outcome=proposed
            )
    with pytest.raises(InvalidStateTransition):
        validate_reconciliation_outcome_isolation(
            original_outcome="FAILED", proposed_outcome="FAILED"
        )


def test_cancellation_and_attempt_creation_are_mutually_exclusive() -> None:
    validate_cancellation_allowed(attempt_marker_exists=False)
    with pytest.raises(InvalidStateTransition):
        validate_cancellation_allowed(attempt_marker_exists=True)
    validate_attempt_creation_allowed(cancellation_committed=False)
    with pytest.raises(InvalidStateTransition):
        validate_attempt_creation_allowed(cancellation_committed=True)


def test_reserved_execution_id_binding() -> None:
    validate_reserved_execution_binding(
        reserved_execution_id="execution-1", execution_id="execution-1"
    )
    with pytest.raises(InvalidStateTransition):
        validate_reserved_execution_binding(
            reserved_execution_id="execution-1", execution_id="execution-2"
        )
    with pytest.raises(InvalidStateTransition):
        validate_reserved_execution_binding(
            reserved_execution_id="", execution_id=""
        )


def test_unknown_state_names_are_rejected() -> None:
    with pytest.raises(InvalidStateTransition):
        validate_proposal_transition(
            status_before="PROPOSED", status_after="DONE"
        )
    with pytest.raises(InvalidStateTransition):
        validate_execution_transition(
            phase_before="QUEUED",
            phase_after="EXECUTING",
            attempt_marker_exists=True,
            verification_reference_present=False,
        )
    with pytest.raises(InvalidStateTransition):
        validate_reconciliation_transition(
            phase_before="PENDING", phase_after="EXECUTING"
        )


def test_state_machine_tests_never_import_the_implementation_oracle() -> None:
    # Guards against a future edit that reintroduces a self-referential oracle.
    import ast

    forbidden = {
        "PROPOSAL_TRANSITIONS",
        "RECONCILIATION_TRANSITIONS",
        "proposal_transition_table",
        "reconciliation_transition_table",
    }
    source = open(__file__, encoding="utf-8").read()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported = {alias.name for alias in node.names}
            assert not (imported & forbidden), imported & forbidden
