"""Phase 0.28.1 contract tests: strictness, binding, and isolation.

No execution exists here. These tests prove the *shapes* fail closed: unknown
fields, unsupported versions, malformed hashes, unbounded values, self-asserted
identity, missing verification references, and reconciliation records that could
rewrite an outcome.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import pytest
from pydantic import BaseModel, ValidationError

from services.incident_service.execution_contracts import (
    ActorContext,
    ApprovalConsumption,
    AttemptMarker,
    AuditEvent,
    AuthorizationDecision,
    DispatchResult,
    ExecutionAttempt,
    ExecutionError,
    ExecutionIdempotencyKey,
    ExecutionOutcomeRecord,
    ExecutionReconciliation,
    ExecutionRecord,
    ExecutionVerification,
    ExpectedPostcondition,
    OperationApproval,
    OperationIntent,
    OperationParameters,
    OperationPrecondition,
    OperationProposal,
    OperationTarget,
    ObservedTargetState,
    PostconditionResult,
    ProposalLifecycleState,
    ReconciliationObservation,
    ReconciliationResolutionRecord,
    RequestIdempotencyRecord,
    RequestIdempotencyScope,
    SourceHashClaim,
    SourceSnapshotDigests,
    SourceSnapshotReference,
    VerificationReference,
    build_execution_idempotency_key,
    compute_parameters_sha256,
    hash_claim_conflicts,
    request_idempotency_key_sha256,
    seal_audit_event,
    seal_execution_verification,
    seal_operation_proposal,
    verification_reference_conflicts,
    verification_reference_from,
)
from services.incident_service.execution_policy import (
    POLICY_VERSION_MISMATCH_CODE,
    PolicyVersionMismatch,
    policy_change_requires_reapproval,
    validate_policy_version_match,
)
from services.incident_service.execution_state import (
    InvalidStateTransition,
    validate_approval_binds_proposal,
    validate_reconciliation_resolution,
)

T0 = datetime(2026, 12, 10, 10, 0, 0, tzinfo=timezone.utc)
T1 = T0 + timedelta(minutes=5)


# ---------------------------------------------------------------------------
# Builders: one valid instance per contract, overridable for negative tests
# ---------------------------------------------------------------------------


def actor(**overrides: Any) -> ActorContext:
    payload: dict[str, Any] = {
        "actor_id": "operator-1",
        "actor_type": "human_operator",
        "identity_provider": "test.trusted-identity",
        "roles": ("operator",),
        "authenticated_at": T0,
    }
    payload.update(overrides)
    return ActorContext(**payload)


def target(**overrides: Any) -> OperationTarget:
    payload: dict[str, Any] = {
        "target_type": "simulated_target",
        "target_id": "sim-target-1",
        "environment": "simulation",
        "target_version": 1,
    }
    payload.update(overrides)
    return OperationTarget(**payload)


def digests(**overrides: Any) -> SourceSnapshotDigests:
    payload: dict[str, Any] = {
        "evidence_format_version": 1,
        "investigation_format_version": 1,
        "remediation_plan_format_version": 1,
        "evidence_sha256": "a" * 64,
        "investigation_sha256": "b" * 64,
        "remediation_plan_sha256": "c" * 64,
    }
    payload.update(overrides)
    return SourceSnapshotDigests(**payload)


def snapshot(**overrides: Any) -> SourceSnapshotReference:
    payload: dict[str, Any] = {
        "snapshot_id": "snapshot-1",
        "incident_id": "incident-1",
        "incident_version": 3,
        "incident_status": "OPEN",
        "digests": digests(),
        "source_snapshot_sha256": "d" * 64,
        "captured_at": T0,
    }
    payload.update(overrides)
    return SourceSnapshotReference(**payload)


def parameters(**overrides: Any) -> OperationParameters:
    payload: dict[str, Any] = {"values": {"marker_value": "ok"}}
    payload.update(overrides)
    return OperationParameters(**payload)


def intent(**overrides: Any) -> OperationIntent:
    params = overrides.pop("parameters", parameters())
    payload: dict[str, Any] = {
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "parameters": params,
        "parameters_sha256": compute_parameters_sha256(params),
        "target": target(),
        "preconditions": (
            OperationPrecondition(
                precondition_id="pre-target-version",
                field="target_version",
                expected=1,
            ),
        ),
        "expected_postconditions": (
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="current_marker",
                expected="ok",
            ),
        ),
        "verifier_strategy_id": "verifier.simulated.marker",
        "verifier_strategy_version": 1,
        "policy_version": "0.28.1",
        "material_incident_fields": (
            "incident_id",
            "incident_version",
            "incident_status",
            "service_name",
            "environment",
            "target_id",
            "target_version",
            "target_current_marker",
        ),
    }
    payload.update(overrides)
    return OperationIntent(**payload)


def proposal(**overrides: Any) -> OperationProposal:
    payload: dict[str, Any] = {
        "proposal_id": "proposal-1",
        "incident_id": "incident-1",
        "intent": intent(),
        "source_snapshot": snapshot(),
        "created_at": T0,
    }
    payload.update(overrides)
    return seal_operation_proposal(**payload)


def approval_decision(**overrides: Any) -> AuthorizationDecision:
    payload: dict[str, Any] = {
        "decision_type": "APPROVAL_AUTHORIZATION",
        "allowed": True,
        "reason_code": "APPROVED_POLICY_PERMITS",
        "policy_version": "0.28.1",
        "actor": actor(),
        "decided_at": T0,
    }
    payload.update(overrides)
    return AuthorizationDecision(**payload)


def approval(**overrides: Any) -> OperationApproval:
    payload: dict[str, Any] = {
        "approval_id": "approval-1",
        "reserved_execution_id": "execution-1",
        "proposal_id": "proposal-1",
        "proposal_sha256": proposal().proposal_sha256,
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "parameters_sha256": compute_parameters_sha256(parameters()),
        "target": target(),
        "verifier_strategy_id": "verifier.simulated.marker",
        "verifier_strategy_version": 1,
        "policy_version": "0.28.1",
        "approver": actor(),
        "authorization": approval_decision(),
        "approved_at": T0,
        "expires_at": T1,
    }
    payload.update(overrides)
    return OperationApproval(**payload)


def attempt_marker(**overrides: Any) -> AttemptMarker:
    payload: dict[str, Any] = {
        "attempt_id": "attempt-1",
        "execution_id": "execution-1",
        "approval_id": "approval-1",
        "execution_idempotency_key_sha256": "e" * 64,
        "marker_committed_at": T0,
    }
    payload.update(overrides)
    return AttemptMarker(**payload)


def observed_state(**overrides: Any) -> ObservedTargetState:
    payload: dict[str, Any] = {
        "target_id": "sim-target-1",
        "environment": "simulation",
        "target_version": 2,
        "current_marker": "ok",
        "observed_at": T0 + timedelta(seconds=10),
    }
    payload.update(overrides)
    return ObservedTargetState(**payload)


def verification(**overrides: Any) -> ExecutionVerification:
    payload: dict[str, Any] = {
        "verification_id": "verification-1",
        "execution_id": "execution-1",
        "attempt_id": "attempt-1",
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "target": target(),
        "verifier_strategy_id": "verifier.simulated.marker",
        "verifier_strategy_version": 1,
        "observed_at": T0 + timedelta(seconds=10),
        "before_observation": observed_state(
            target_version=1, current_marker="old"
        ),
        "after_observation": observed_state(),
        "required_postcondition_ids": ("post-marker",),
        "checked_postcondition_ids": ("post-marker",),
        "passed_postcondition_ids": ("post-marker",),
        "failed_postcondition_ids": (),
        "postcondition_results": (
            PostconditionResult(
                postcondition_id="post-marker",
                satisfied=True,
                observed_value="ok",
            ),
        ),
        "inconclusive_reasons": (),
        "classification": "SUCCEEDED",
    }
    payload.update(overrides)
    return seal_execution_verification(**payload)


def verification_reference(
    record: ExecutionVerification | None = None, **overrides: Any
) -> VerificationReference:
    record = verification() if record is None else record
    payload: dict[str, Any] = {
        "verification_id": record.verification_id,
        "verification_sha256": record.verification_sha256,
        "execution_id": record.execution_id,
        "attempt_id": record.attempt_id,
        "classification": record.classification,
        "verifier_strategy_id": record.verifier_strategy_id,
        "verifier_strategy_version": record.verifier_strategy_version,
        "observed_at": record.observed_at,
    }
    payload.update(overrides)
    return VerificationReference(**payload)


def outcome_record(**overrides: Any) -> ExecutionOutcomeRecord:
    payload: dict[str, Any] = {
        "execution_id": "execution-1",
        "approval_id": "approval-1",
        "attempt_id": "attempt-1",
        "outcome": "SUCCEEDED",
        "verification_reference": verification_reference(),
        "final_execution_version": 4,
        "classified_at": T1,
    }
    payload.update(overrides)
    return ExecutionOutcomeRecord(**payload)


def execution_record(**overrides: Any) -> ExecutionRecord:
    payload: dict[str, Any] = {
        "execution_id": "execution-1",
        "approval_id": "approval-1",
        "proposal_id": "proposal-1",
        "proposal_sha256": proposal().proposal_sha256,
        "incident_id": "incident-1",
        "phase": "PREFLIGHT",
        "execution_version": 1,
        "created_at": T0,
        "updated_at": T0,
    }
    payload.update(overrides)
    return ExecutionRecord(**payload)


def reconciliation(**overrides: Any) -> ExecutionReconciliation:
    payload: dict[str, Any] = {
        "reconciliation_id": "reconciliation-1",
        "execution_id": "execution-1",
        "original_outcome": "UNKNOWN",
        "reconciliation_phase": "PENDING",
        "created_at": T0,
        "updated_at": T0,
    }
    payload.update(overrides)
    return ExecutionReconciliation(**payload)


def audit_event(**overrides: Any) -> AuditEvent:
    payload: dict[str, Any] = {
        "event_id": "event-1",
        "event_type": "execution_outcome_classified",
        "occurred_at": T1,
        "actor": actor(),
        "execution_id": "execution-1",
        "state_before": "VERIFYING",
        "state_after": "TERMINAL",
        "reason_code": None,
        "details": {"postcondition_count": 1, "simulated": True},
    }
    payload.update(overrides)
    return seal_audit_event(**payload)


def request_scope(**overrides: Any) -> RequestIdempotencyScope:
    payload: dict[str, Any] = {
        "actor_id": "operator-1",
        "request_operation": "proposal.create",
        "resource_scope": "incident-1",
    }
    payload.update(overrides)
    return RequestIdempotencyScope(**payload)


def request_record(**overrides: Any) -> RequestIdempotencyRecord:
    payload: dict[str, Any] = {
        "idempotency_key_sha256": "f" * 64,
        "scope": request_scope(),
        "request_payload_sha256": "1" * 64,
        "linked_resource_type": "proposal",
        "linked_resource_id": "proposal-1",
        "response_reference": "proposal-1",
        "created_at": T0,
    }
    payload.update(overrides)
    return RequestIdempotencyRecord(**payload)


def idempotency_key(**overrides: Any) -> ExecutionIdempotencyKey:
    payload: dict[str, Any] = {
        "execution_id": "execution-1",
        "approval_id": "approval-1",
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "target": target(),
        "canonical_parameters_sha256": compute_parameters_sha256(parameters()),
    }
    payload.update(overrides)
    return build_execution_idempotency_key(**payload)


# Factories used by the parametrized strictness tests. Each accepts the complete
# valid payload as keyword arguments.
_CONTRACT_FACTORIES: dict[str, Callable[..., BaseModel]] = {
    "SourceSnapshotDigests": digests,
    "SourceSnapshotReference": snapshot,
    "SourceHashClaim": lambda **kw: SourceHashClaim(
        **{"incident_id": "incident-1", "evidence_sha256": "a" * 64, **kw}
    ),
    "ActorContext": actor,
    "OperationTarget": target,
    "OperationParameters": parameters,
    "OperationPrecondition": lambda **kw: OperationPrecondition(
        **{"precondition_id": "pre", "field": "target_version", "expected": 1, **kw}
    ),
    "ExpectedPostcondition": lambda **kw: ExpectedPostcondition(
        **{"postcondition_id": "post", "field": "current_marker", "expected": "ok", **kw}
    ),
    "OperationIntent": intent,
    "OperationProposal": proposal,
    "ProposalLifecycleState": lambda **kw: ProposalLifecycleState(
        **{
            "proposal_id": "proposal-1",
            "proposal_status": "PROPOSED",
            "version": 1,
            "updated_at": T0,
            **kw,
        }
    ),
    "AuthorizationDecision": approval_decision,
    "OperationApproval": approval,
    "ApprovalConsumption": lambda **kw: ApprovalConsumption(
        **{
            "approval_id": "approval-1",
            "reserved_execution_id": "execution-1",
            "consumed_execution_id": "execution-1",
            "consumed_at": T0,
            **kw,
        }
    ),
    "AttemptMarker": attempt_marker,
    "DispatchResult": lambda **kw: DispatchResult(
        **{"dispatch_status": "RETURNED", "observed_at": T0, **kw}
    ),
    "ExecutionAttempt": lambda **kw: ExecutionAttempt(
        **{
            "attempt_id": "attempt-1",
            "execution_id": "execution-1",
            "execution_idempotency_key_sha256": "e" * 64,
            "marker_committed_at": T0,
            **kw,
        }
    ),
    "ObservedTargetState": observed_state,
    "PostconditionResult": lambda **kw: PostconditionResult(
        **{"postcondition_id": "post", "satisfied": True, **kw}
    ),
    "VerificationReference": verification_reference,
    "ExecutionVerification": verification,
    "ExecutionRecord": execution_record,
    "ExecutionOutcomeRecord": outcome_record,
    "ReconciliationObservation": lambda **kw: ReconciliationObservation(
        **{"observation_id": "obs-1", "target_state": observed_state(), **kw}
    ),
    "ExecutionReconciliation": reconciliation,
    "ReconciliationResolutionRecord": lambda **kw: ReconciliationResolutionRecord(
        **{
            "reconciliation_id": "reconciliation-1",
            "execution_id": "execution-1",
            "resolution": "APPLIED",
            "resolved_at": T1,
            **kw,
        }
    ),
    "AuditEvent": audit_event,
    "ExecutionError": lambda **kw: ExecutionError(
        **{"code": "PREFLIGHT_CONFLICT", **kw}
    ),
    "RequestIdempotencyScope": request_scope,
    "RequestIdempotencyRecord": request_record,
    "ExecutionIdempotencyKey": idempotency_key,
}


# ---------------------------------------------------------------------------
# Strictness: every contract rejects unknown fields and unsupported versions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(_CONTRACT_FACTORIES))
def test_every_contract_rejects_unknown_fields(name: str) -> None:
    factory = _CONTRACT_FACTORIES[name]
    with pytest.raises(ValidationError):
        factory(unexpected_field="not part of the contract")


@pytest.mark.parametrize("name", sorted(_CONTRACT_FACTORIES))
def test_every_contract_rejects_unsupported_contract_version(name: str) -> None:
    factory = _CONTRACT_FACTORIES[name]
    with pytest.raises(ValidationError):
        factory(contract_version=2)


def test_parameter_values_reject_floats_nan_and_infinity() -> None:
    for value in (1.5, float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            OperationParameters(values={"marker_value": value})


def test_parameter_values_are_immutable_and_order_independent() -> None:
    first = OperationParameters(values={"b": 2, "a": "x"})
    second = OperationParameters(values={"a": "x", "b": 2})
    assert isinstance(first.values, tuple)
    assert first.values == second.values
    assert compute_parameters_sha256(first) == compute_parameters_sha256(second)
    with pytest.raises(ValidationError):
        OperationParameters(values={"NotLowercase": 1})
    with pytest.raises(ValidationError):
        OperationParameters(values={})


def test_bounded_fields_reject_oversized_values() -> None:
    with pytest.raises(ValidationError):
        parameters(values={"marker_value": "x" * 501})
    with pytest.raises(ValidationError):
        actor(roles=tuple(f"role-{index}" for index in range(17)))
    with pytest.raises(ValidationError):
        audit_event(details={f"key_{i}": 1 for i in range(17)})
    with pytest.raises(ValidationError):
        audit_event(details={"note": "x" * 301})
    with pytest.raises(ValidationError):
        intent(preconditions=tuple(
            OperationPrecondition(
                precondition_id=f"pre-{index}",
                field="target_version",
                expected=1,
            )
            for index in range(17)
        ))


def test_malformed_hashes_are_rejected() -> None:
    for bad_hash in (
        "A" * 64,
        "a" * 63,
        "a" * 65,
        "g" * 64,
        "not-a-digest",
    ):
        with pytest.raises(ValidationError):
            snapshot(source_snapshot_sha256=bad_hash)
        with pytest.raises(ValidationError):
            SourceHashClaim(incident_id="incident-1", evidence_sha256=bad_hash)


def test_timestamps_require_timezone_and_explicit_values() -> None:
    with pytest.raises(ValidationError):
        actor(authenticated_at=datetime(2026, 12, 10, 10, 0))
    with pytest.raises(ValidationError):
        actor(authenticated_at=1765360800)
    # Aware timestamps from another offset are accepted; canonicalization
    # normalizes them later.
    shifted = datetime(2026, 12, 10, 15, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert actor(authenticated_at=shifted).authenticated_at == shifted


# ---------------------------------------------------------------------------
# Source provenance: server authority versus client claims
# ---------------------------------------------------------------------------


def test_server_snapshot_authority_is_not_client_settable() -> None:
    with pytest.raises(ValidationError):
        snapshot(hashes_computed_by="client")
    with pytest.raises(ValidationError):
        SourceHashClaim(
            incident_id="incident-1",
            evidence_sha256="a" * 64,
            claim_source="server",
        )
    assert snapshot().hashes_computed_by == "server"
    assert SourceHashClaim(
        incident_id="incident-1", evidence_sha256="a" * 64
    ).claim_source == "client"


def test_client_claim_comparison_matches_server_values_and_detects_conflicts() -> None:
    server = snapshot()
    matching = SourceHashClaim(
        incident_id="incident-1",
        evidence_sha256="a" * 64,
        investigation_sha256="b" * 64,
        remediation_plan_sha256="c" * 64,
    )
    assert hash_claim_conflicts(server=server, claim=matching) == ()

    mismatched = SourceHashClaim(
        incident_id="incident-1",
        evidence_sha256="f" * 64,
        investigation_sha256="b" * 64,
    )
    assert hash_claim_conflicts(server=server, claim=mismatched) == (
        "evidence_sha256",
    )

    cross_incident = SourceHashClaim(
        incident_id="incident-2", evidence_sha256="a" * 64
    )
    assert "incident_id" in hash_claim_conflicts(
        server=server, claim=cross_incident
    )


def test_hash_claim_requires_at_least_one_digest() -> None:
    with pytest.raises(ValidationError):
        SourceHashClaim(incident_id="incident-1")
    assert SourceHashClaim(
        incident_id="incident-1", remediation_plan_sha256="c" * 64
    ).claim_source == "client"


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


def test_actor_context_cannot_be_unauthenticated_or_self_sourced() -> None:
    with pytest.raises(ValidationError):
        actor(authenticated=False)
    with pytest.raises(ValidationError):
        actor(identity_source="request_body")
    with pytest.raises(ValidationError):
        actor(expires_at=T0 - timedelta(seconds=1))
    assert actor().authenticated is True


def test_identity_fields_are_not_present_on_proposal_or_approval() -> None:
    for forbidden in ("approver_id", "actor_id", "username", "email", "role"):
        assert forbidden not in OperationProposal.model_fields
        assert forbidden not in OperationApproval.model_fields
    assert "approver" in OperationApproval.model_fields


# ---------------------------------------------------------------------------
# Proposals and approvals
# ---------------------------------------------------------------------------


def _model_kwargs(model: BaseModel) -> dict[str, Any]:
    return {name: getattr(model, name) for name in type(model).model_fields}


def test_proposal_hash_recomputes_and_tampering_is_rejected() -> None:
    sealed = proposal()
    assert len(sealed.proposal_sha256) == 64
    tampered = _model_kwargs(sealed)
    tampered["proposal_sha256"] = "0" * 64
    with pytest.raises(ValidationError):
        OperationProposal(**tampered)
    with pytest.raises(ValidationError):
        # A different intent cannot reuse the original hash.
        OperationProposal(
            proposal_id=sealed.proposal_id,
            incident_id=sealed.incident_id,
            intent=intent(operation_version=2),
            source_snapshot=sealed.source_snapshot,
            created_at=sealed.created_at,
            proposal_sha256=sealed.proposal_sha256,
        )


def test_proposal_requires_matching_source_incident() -> None:
    with pytest.raises(ValidationError):
        proposal(incident_id="incident-2")


def test_approval_requires_reserved_execution_id() -> None:
    with pytest.raises(ValidationError):
        approval(reserved_execution_id=None)
    with pytest.raises(ValidationError):
        approval(reserved_execution_id="")


def test_approval_binds_every_operation_defining_field() -> None:
    fields = set(OperationApproval.model_fields)
    assert {
        "approval_id",
        "reserved_execution_id",
        "proposal_id",
        "proposal_sha256",
        "operation_id",
        "operation_version",
        "parameters_sha256",
        "target",
        "verifier_strategy_id",
        "verifier_strategy_version",
        "policy_version",
        "approval_purpose",
        "max_attempts",
        "execution_profile",
        "approver",
        "authorization",
        "approved_at",
        "expires_at",
    } <= fields
    sealed = approval()
    assert sealed.reserved_execution_id == "execution-1"
    assert sealed.max_attempts == 1
    assert sealed.execution_profile == "simulation_only"


def test_approval_requires_an_allowed_approval_authorization() -> None:
    denied = approval_decision(
        allowed=False, reason_code="DENIED_ACTOR_NOT_PERMITTED"
    )
    with pytest.raises(ValidationError):
        approval(authorization=denied)
    dispatch_decision = approval_decision(
        decision_type="DISPATCH_AUTHORIZATION"
    )
    with pytest.raises(ValidationError):
        approval(authorization=dispatch_decision)
    other_actor = approval_decision(actor=actor(actor_id="operator-2"))
    with pytest.raises(ValidationError):
        approval(authorization=other_actor)


def test_approval_must_bind_the_exact_proposal_and_operation_fields() -> None:
    exact = proposal()
    validate_approval_binds_proposal(approval=approval(), proposal=exact)

    with pytest.raises(InvalidStateTransition):
        validate_approval_binds_proposal(
            approval=approval(policy_version="0.28.2"), proposal=exact
        )
    with pytest.raises(InvalidStateTransition):
        validate_approval_binds_proposal(
            approval=approval(target=target(target_version=9)), proposal=exact
        )
    with pytest.raises(InvalidStateTransition):
        validate_approval_binds_proposal(
            approval=approval(proposal_id="proposal-2"), proposal=exact
        )
    with pytest.raises(InvalidStateTransition):
        validate_approval_binds_proposal(
            approval=approval(proposal_sha256="0" * 64), proposal=exact
        )


def test_approval_must_expire_after_it_is_granted() -> None:
    with pytest.raises(ValidationError):
        approval(expires_at=T0)
    with pytest.raises(ValidationError):
        approval(expires_at=T0 - timedelta(minutes=1))


def test_approval_consumption_must_use_the_reserved_execution_id() -> None:
    consumption = ApprovalConsumption(
        approval_id="approval-1",
        reserved_execution_id="execution-1",
        consumed_execution_id="execution-1",
        consumed_at=T1,
    )
    assert consumption.consumed_execution_id == "execution-1"
    with pytest.raises(ValidationError):
        ApprovalConsumption(
            approval_id="approval-1",
            reserved_execution_id="execution-1",
            consumed_execution_id="execution-2",
            consumed_at=T1,
        )


def test_policy_version_mismatch_requires_a_new_proposal_and_approval() -> None:
    validate_policy_version_match(
        approved_policy_version="0.28.1", active_policy_version="0.28.1"
    )
    with pytest.raises(PolicyVersionMismatch) as error:
        validate_policy_version_match(
            approved_policy_version="0.28.1", active_policy_version="0.28.2"
        )
    assert error.value.reason_code == POLICY_VERSION_MISMATCH_CODE
    assert policy_change_requires_reapproval(
        approved_policy_version="0.28.1", active_policy_version="0.28.2"
    )
    assert not policy_change_requires_reapproval(
        approved_policy_version="0.28.1", active_policy_version="0.28.1"
    )


# ---------------------------------------------------------------------------
# Attempts
# ---------------------------------------------------------------------------


def test_attempt_marker_declares_marked_status_and_no_effect_claim() -> None:
    marker = attempt_marker()
    assert marker.attempt_status == "MARKED"
    assert "outcome" not in AttemptMarker.model_fields
    assert "verified" not in AttemptMarker.model_fields
    with pytest.raises(ValidationError):
        attempt_marker(attempt_status="SUCCEEDED")


def test_attempt_timeline_requires_intent_before_result() -> None:
    result = DispatchResult(dispatch_status="RETURNED", observed_at=T0 + timedelta(seconds=2))
    with pytest.raises(ValidationError):
        ExecutionAttempt(
            attempt_id="attempt-1",
            execution_id="execution-1",
            execution_idempotency_key_sha256="e" * 64,
            marker_committed_at=T0,
            dispatch_result=result,
        )
    with pytest.raises(ValidationError):
        ExecutionAttempt(
            attempt_id="attempt-1",
            execution_id="execution-1",
            execution_idempotency_key_sha256="e" * 64,
            marker_committed_at=T0,
            dispatch_intent_recorded_at=T0 - timedelta(seconds=1),
        )
    with pytest.raises(ValidationError):
        ExecutionAttempt(
            attempt_id="attempt-1",
            execution_id="execution-1",
            execution_idempotency_key_sha256="e" * 64,
            marker_committed_at=T0,
            dispatch_intent_recorded_at=T0,
            dispatch_result=DispatchResult(
                dispatch_status="TIMEOUT",
                error_code="DISPATCH_RESULT_MISSING",
                observed_at=T0 - timedelta(seconds=1),
            ),
        )


def test_dispatch_result_is_never_effect_evidence() -> None:
    result = DispatchResult(dispatch_status="RETURNED", observed_at=T0)
    assert result.is_effect_evidence is False
    with pytest.raises(ValidationError):
        DispatchResult(
            dispatch_status="RETURNED", observed_at=T0, is_effect_evidence=True
        )
    with pytest.raises(ValidationError):
        DispatchResult(dispatch_status="ERROR", observed_at=T0)


# ---------------------------------------------------------------------------
# Verification and terminal outcomes
# ---------------------------------------------------------------------------


def test_verification_classification_matrix() -> None:
    # All required postconditions pass -> SUCCEEDED.
    assert verification().classification == "SUCCEEDED"

    two_required = {
        "required_postcondition_ids": ("post-marker", "post-version"),
        "checked_postcondition_ids": ("post-marker", "post-version"),
        "postcondition_results": (
            PostconditionResult(
                postcondition_id="post-marker", satisfied=True, observed_value="ok"
            ),
            PostconditionResult(
                postcondition_id="post-version", satisfied=False, observed_value=1
            ),
        ),
    }
    partial = verification(
        classification="PARTIAL",
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=("post-version",),
        **two_required,
    )
    assert partial.classification == "PARTIAL"

    failed = verification(
        classification="FAILED",
        passed_postcondition_ids=(),
        failed_postcondition_ids=("post-marker",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker", satisfied=False, observed_value="old"
            ),
        ),
    )
    assert failed.classification == "FAILED"

    unknown = verification(
        classification="UNKNOWN",
        passed_postcondition_ids=(),
        failed_postcondition_ids=(),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker", satisfied=False, observed_value=None
            ),
        ),
        inconclusive_reasons=("target could not be read",),
    )
    assert unknown.classification == "UNKNOWN"

    # SUCCEEDED while a required postcondition failed is impossible.
    with pytest.raises(ValidationError):
        verification(
            passed_postcondition_ids=(),
            failed_postcondition_ids=("post-marker",),
            postcondition_results=(
                PostconditionResult(
                    postcondition_id="post-marker",
                    satisfied=False,
                    observed_value="old",
                ),
            ),
        )
    # PARTIAL requires at least one observed effect.
    with pytest.raises(ValidationError):
        verification(
            classification="PARTIAL",
            passed_postcondition_ids=(),
            failed_postcondition_ids=("post-marker",),
            postcondition_results=(
                PostconditionResult(
                    postcondition_id="post-marker", satisfied=False
                ),
            ),
        )
    # PARTIAL cannot leave a required postcondition unclassified.
    with pytest.raises(ValidationError):
        verification(
            classification="PARTIAL",
            passed_postcondition_ids=("post-marker",),
            failed_postcondition_ids=(),
            **two_required,
        )
    # UNKNOWN requires an explicit inconclusive reason.
    with pytest.raises(ValidationError):
        verification(
            classification="UNKNOWN",
            passed_postcondition_ids=(),
            failed_postcondition_ids=(),
            postcondition_results=(
                PostconditionResult(
                    postcondition_id="post-marker", satisfied=False
                ),
            ),
        )
    # BLOCKED/CANCELLED are not verifier classifications.
    with pytest.raises(ValidationError):
        verification(classification="BLOCKED")


def test_verification_reference_must_match_the_full_verification() -> None:
    record = verification()
    reference = verification_reference_from(record)
    assert verification_reference_conflicts(
        verification=record, reference=reference
    ) == ()
    forged = verification_reference(record, classification="PARTIAL")
    assert "classification" in verification_reference_conflicts(
        verification=record, reference=forged
    )


def test_verification_digest_tamper_is_rejected() -> None:
    tampered = _model_kwargs(verification())
    tampered["verification_sha256"] = "0" * 64
    with pytest.raises(ValidationError):
        ExecutionVerification(**tampered)


@pytest.mark.parametrize("outcome", ["SUCCEEDED", "FAILED", "PARTIAL"])
def test_success_failure_and_partial_require_verification_reference(
    outcome: str,
) -> None:
    with pytest.raises(ValidationError):
        outcome_record(outcome=outcome, verification_reference=None)
    with pytest.raises(ValidationError):
        ExecutionRecord(
            execution_id="execution-1",
            approval_id="approval-1",
            proposal_id="proposal-1",
            proposal_sha256=proposal().proposal_sha256,
            incident_id="incident-1",
            phase="TERMINAL",
            outcome=outcome,
            execution_version=4,
            attempt_id="attempt-1",
            created_at=T0,
            updated_at=T1,
        )


def test_blocked_and_cancelled_are_pre_attempt_only() -> None:
    for outcome in ("BLOCKED", "CANCELLED"):
        record = outcome_record(
            outcome=outcome, attempt_id=None, verification_reference=None
        )
        assert record.attempt_id is None
        with pytest.raises(ValidationError):
            outcome_record(
                outcome=outcome,
                attempt_id="attempt-1",
                verification_reference=None,
            )


def test_unknown_requires_an_attempt_and_does_not_rewrite() -> None:
    record = outcome_record(
        outcome="UNKNOWN", attempt_id="attempt-1", verification_reference=None
    )
    assert record.outcome == "UNKNOWN"
    with pytest.raises(ValidationError):
        outcome_record(outcome="UNKNOWN", attempt_id=None)
    # A terminal outcome record is frozen: no field can be rewritten in place.
    with pytest.raises(ValidationError):
        record.outcome = "SUCCEEDED"


def test_execution_record_phase_and_outcome_are_separate() -> None:
    preflight = execution_record()
    assert preflight.outcome is None
    with pytest.raises(ValidationError):
        execution_record(outcome="BLOCKED")
    with pytest.raises(ValidationError):
        execution_record(phase="TERMINAL")
    with pytest.raises(ValidationError):
        execution_record(phase="EXECUTING")
    with pytest.raises(ValidationError):
        execution_record(
            phase="EXECUTING",
            attempt_id="attempt-1",
            verification_reference=verification_reference(),
        )
    blocked = execution_record(phase="TERMINAL", outcome="BLOCKED", attempt_id=None)
    assert blocked.outcome == "BLOCKED"


# ---------------------------------------------------------------------------
# Reconciliation isolation
# ---------------------------------------------------------------------------


def test_reconciliation_is_limited_to_unknown_and_has_no_outcome_field() -> None:
    record = reconciliation()
    assert record.original_outcome == "UNKNOWN"
    assert record.reconciliation_phase == "PENDING"
    with pytest.raises(ValidationError):
        reconciliation(original_outcome="SUCCEEDED")
    for forbidden in (
        "outcome",
        "execution_outcome",
        "verification_reference",
        "attempt_id",
        "dispatch_result",
    ):
        assert forbidden not in ExecutionReconciliation.model_fields
    assert "resolution" not in ExecutionReconciliation.model_fields


def test_reconciliation_resolution_is_separate_from_lifecycle() -> None:
    resolution = ReconciliationResolutionRecord(
        reconciliation_id="reconciliation-1",
        execution_id="execution-1",
        resolution="APPLIED",
        resolved_at=T1,
    )
    assert resolution.reconciliation_phase == "COMPLETED"
    with pytest.raises(ValidationError):
        ReconciliationResolutionRecord(
            reconciliation_id="reconciliation-1",
            execution_id="execution-1",
            resolution="UNKNOWN",
            resolved_at=T1,
        )
    validate_reconciliation_resolution(
        original_execution_outcome="UNKNOWN",
        reconciliation_phase="COMPLETED",
        resolution="APPLIED",
    )
    with pytest.raises(InvalidStateTransition):
        validate_reconciliation_resolution(
            original_execution_outcome="SUCCEEDED",
            reconciliation_phase="COMPLETED",
            resolution="APPLIED",
        )
    with pytest.raises(InvalidStateTransition):
        validate_reconciliation_resolution(
            original_execution_outcome="UNKNOWN",
            reconciliation_phase="IN_PROGRESS",
            resolution="APPLIED",
        )


def test_pending_reconciliation_cannot_carry_observations() -> None:
    with pytest.raises(ValidationError):
        reconciliation(
            observations=(
                ReconciliationObservation(
                    observation_id="obs-1", target_state=observed_state()
                ),
            )
        )


# ---------------------------------------------------------------------------
# Audit and bounded errors
# ---------------------------------------------------------------------------


def test_audit_event_rejects_sensitive_keys_and_unbounded_details() -> None:
    for key in ("token", "api_key", "authorization_header", "password"):
        with pytest.raises(ValidationError):
            audit_event(details={key: "value"})
    with pytest.raises(ValidationError):
        audit_event(details={"Bad Key": "value"})
    with pytest.raises(ValidationError):
        audit_event(details={"note": ["not", "a", "scalar"]})
    with pytest.raises(ValidationError):
        audit_event(event_type="arbitrary_free_text_event")
    with pytest.raises(ValidationError):
        audit_event(state_after="terminal")  # exact upper-case state tokens only


def test_audit_event_checksum_is_recomputable_and_not_a_signature() -> None:
    event = audit_event()
    assert len(event.event_sha256) == 64
    tampered = _model_kwargs(event)
    tampered["event_sha256"] = "0" * 64
    with pytest.raises(ValidationError):
        AuditEvent(**tampered)


def test_execution_error_rejects_free_form_text_fields() -> None:
    error = ExecutionError(code="PREFLIGHT_CONFLICT", retryable=False)
    assert error.code == "PREFLIGHT_CONFLICT"
    with pytest.raises(ValidationError):
        ExecutionError(code="PREFLIGHT_CONFLICT", message="Traceback ...")
    with pytest.raises(ValidationError):
        ExecutionError(code="PREFLIGHT_CONFLICT", exception_text="Traceback ...")
    with pytest.raises(ValidationError):
        ExecutionError(code="RuntimeError: boom")


# ---------------------------------------------------------------------------
# Idempotency contracts
# ---------------------------------------------------------------------------


def test_request_idempotency_never_retains_the_raw_key() -> None:
    record = request_record()
    assert record.status == "ACTIVE"
    assert "idempotency_key" not in RequestIdempotencyRecord.model_fields
    assert "idempotency_key_sha256" in RequestIdempotencyRecord.model_fields

    first = request_idempotency_key_sha256(
        raw_key="client-key-1", scope=request_scope()
    )
    second = request_idempotency_key_sha256(
        raw_key="client-key-1", scope=request_scope()
    )
    assert first == second
    other_scope = request_idempotency_key_sha256(
        raw_key="client-key-1",
        scope=request_scope(resource_scope="incident-2"),
    )
    assert first != other_scope
    with pytest.raises(ValueError):
        request_idempotency_key_sha256(raw_key="", scope=request_scope())


def test_request_idempotency_tombstone_retains_key_identity() -> None:
    tombstone = request_record(status="TOMBSTONE", tombstoned_at=T1)
    assert tombstone.status == "TOMBSTONE"
    assert tombstone.idempotency_key_sha256
    with pytest.raises(ValidationError):
        request_record(status="TOMBSTONE")
    with pytest.raises(ValidationError):
        request_record(tombstoned_at=T1)
    with pytest.raises(ValidationError):
        request_record(status="TOMBSTONE", tombstoned_at=T0 - timedelta(seconds=1))


def test_execution_idempotency_key_is_stable_and_intent_bound() -> None:
    first = idempotency_key()
    # Attempt, lease, worker, and retry detail is not part of the key.
    assert first.key_sha256 == idempotency_key().key_sha256
    # A distinct execution intent changes the key.
    assert (
        first.key_sha256
        != idempotency_key(execution_id="execution-2").key_sha256
    )
    other_parameters = parameters(values={"marker_value": "different"})
    assert first.key_sha256 != idempotency_key(
        canonical_parameters_sha256=compute_parameters_sha256(other_parameters)
    ).key_sha256
    with pytest.raises(ValidationError):
        ExecutionIdempotencyKey(
            execution_id="execution-1",
            approval_id="approval-1",
            operation_id="simulated.set_marker",
            operation_version=1,
            target=target(),
            canonical_parameters_sha256=compute_parameters_sha256(parameters()),
            key_sha256="0" * 64,
        )


# ---------------------------------------------------------------------------
# Frozen records
# ---------------------------------------------------------------------------


def test_records_are_frozen() -> None:
    sealed = proposal()
    with pytest.raises(ValidationError):
        sealed.proposal_sha256 = "0" * 64
    with pytest.raises(ValidationError):
        approval().policy_version = "0.28.2"
    with pytest.raises(ValidationError):
        attempt_marker().attempt_status = "SUCCEEDED"
