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
    INT_BOUND,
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
    validate_verification_binds_intent,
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
                status="SATISFIED",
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
        "details": (("postcondition_count", 1), ("simulated", True)),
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
        **{"postcondition_id": "post", "status": "SATISFIED", **kw}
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

    # Policy version mismatch is now caught by the OperationApproval model
    # validator (Correction C1); the model rejects it before validation reaches
    # validate_approval_binds_proposal.
    with pytest.raises(ValueError, match="approval requires authorization.policy_version"):
        approval(policy_version="0.28.2")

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
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
                observed_value=1,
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
                postcondition_id="post-marker",
                status="NOT_SATISFIED",
                observed_value="old",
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
                postcondition_id="post-marker", status="INCONCLUSIVE"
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
                    status="NOT_SATISFIED",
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
                    postcondition_id="post-marker", status="NOT_SATISFIED"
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
                    postcondition_id="post-marker", status="INCONCLUSIVE"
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


# ---------------------------------------------------------------------------
# Correction B.1: valid version transition remains accepted
# (intent and verification.target both carry version 1; after_observation reports 2)
def test_valid_version_transition_accepted() -> None:
    """Valid version transition remains accepted.

    The approved intent and verification.target both carry version 1; after_observation
    reports version 2; the approved postcondition expects 2; validate_verification_binds_intent succeeds.
    """
    intent_v1 = intent(
        expected_postconditions=(
            ExpectedPostcondition(postcondition_id="post-marker", field="current_marker", expected="ok"),
            ExpectedPostcondition(postcondition_id="post-version", field="target_version", expected=2),
        ),
    )
    verification_v1_after2 = verification(
        after_observation=observed_state(target_version=2),
        required_postcondition_ids=("post-marker", "post-version"),
        checked_postcondition_ids=("post-marker", "post-version"),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        passed_postcondition_ids=("post-marker", "post-version"),
        failed_postcondition_ids=(),
        classification="SUCCEEDED",
    )
    validate_verification_binds_intent(
        verification=verification_v1_after2,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )


# ---------------------------------------------------------------------------
# Correction B.2: verification target-version drift is rejected
# (drift in target_version while identity/environment are correct)
def test_verification_target_version_drift_rejected() -> None:
    """Verification target-version drift is rejected.

    Keep target type, target ID, and environment correct, but set verification.target.target_version
    to a value different from the approved intent. Assert that the binding validator rejects
    it with an error mentioning target_version.
    """
    # target and observed_state are built-in helpers in this module; use the module-level builders

    # Build intent with target_version=1
    intent_drift = intent(target=target(target_version=1))

    # Build verification with target_version=2 (drift!) but correct identity/environment
    verification_drift = verification(
        target=target(target_version=2),  # drift: 2 vs approved 1
        after_observation=observed_state(target_version=2),
        required_postcondition_ids=("post-marker",),
        checked_postcondition_ids=("post-marker",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
        ),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=(),
        classification="SUCCEEDED",
    )

    # The validator should reject verification target-version drift.
    with pytest.raises(ValueError, match="target_version"):
        validate_verification_binds_intent(
            verification=verification_drift,
            intent=intent_drift,
            execution_id="execution-1",
            attempt_id="attempt-1",
        )


# ---------------------------------------------------------------------------
# Correction B.3: post-observation version remains independent
# (after_observation.target_version differs but verification.target matches intent)
def test_post_observation_version_independent() -> None:
    """Post-observation version remains independent.

    Keep verification.target.target_version equal to the approved version and change only
    after_observation.target_version to the expected post-operation version. The validator
    should continue to accept it when the postcondition is satisfied.
    """
    intent_v1 = intent(
        expected_postconditions=(
            ExpectedPostcondition(postcondition_id="post-marker", field="current_marker", expected="ok"),
        ),
    )
    verification_v1_obs2 = verification(
        after_observation=observed_state(target_version=2),
        required_postcondition_ids=("post-marker",),
        checked_postcondition_ids=("post-marker",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
        ),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=(),
        classification="SUCCEEDED",
    )
    # verification.target still has target_version=1 (matches intent),
    # after_observation.target_version=2 (legitimate post-op observation)
    validate_verification_binds_intent(
        verification=verification_v1_obs2,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )


# ---------------------------------------------------------------------------
# Correction B.4: readable pre-observation matching target version is accepted
# ---------------------------------------------------------------------------
def test_readable_pre_observation_matching_accepted() -> None:
    """Readable pre-observation matching target version is accepted.

    Constructs an approved intent and a verification whose before_observation
    carries a readable target_version equal to the approved intent target version.
    The cross-record validator must return normally: a matching readable
    before-observation is accepted.
    """
    # Approved intent with target_version=1
    intent_v1 = intent(
        target=target(target_version=1),
    )

    # Verification with before_observation explicitly constructed:
    # target_version=1, readable=True, matching the approved intent.
    before_obs = observed_state(
        target_version=1,
        target_version_readable=True,
        current_marker="old",
    )
    verification_v1 = verification(
        before_observation=before_obs,
        after_observation=observed_state(
            target_version=1,
            current_marker="ok",
        ),
        target=target(target_version=1),
    )

    # Cross-record validator should accept the matching readable pre-observation.
    validate_verification_binds_intent(
        verification=verification_v1,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )

# ---------------------------------------------------------------------------
# Correction B.5: mismatching readable pre-observation target version is rejected
# ---------------------------------------------------------------------------
def test_mismatching_readable_pre_observation_rejected() -> None:
    """Mismatching readable pre-observation target version is rejected.

    Constructs an approved intent with target_version=1 and a verification whose
    before_observation carries a readable target_version=2, which contradicts
    the approved intent.  The cross-record validator must raise ValueError
    identifying the before-observation target-version conflict.
    """
    # Approved intent with target_version=1
    intent_v1 = intent(
        target=target(target_version=1),
    )

    # Verification with before_observation target_version=2 (mismatch!) but
    # readable=True.  The validator must reject this.
    before_obs = observed_state(
        target_version=2,
        target_version_readable=True,
        current_marker="old",
    )
    verification_drift = verification(
        before_observation=before_obs,
        after_observation=observed_state(
            target_version=1,
            current_marker="ok",
        ),
        target=target(target_version=1),
    )

    # The validator must reject the mismatching readable pre-observation.
    with pytest.raises(ValueError, match="before_observation.*target_version"):
        validate_verification_binds_intent(
            verification=verification_drift,
            intent=intent_v1,
            execution_id="execution-1",
            attempt_id="attempt-1",
        )

# ---------------------------------------------------------------------------
# Correction B.6: unreadable pre-observation is not treated as proof of a match
# ---------------------------------------------------------------------------
def test_unreadable_pre_observation_not_proof_of_match() -> None:
    """Unreadable pre-observation is not treated as proof of a match.

    Constructs a verification whose before_observation exists but has
    target_version=None and target_version_readable=False.  The cross-record
    validator must NOT raise a ValueError about a target-version mismatch,
    because an unreadable value carries no known comparison and should not
    be treated as proof that the precondition was satisfied.

    The model's unreadability invariant is enforced explicitly: an unreadable
    target_version cannot carry an observed value.
    """
    # Approved intent with target_version=1
    intent_v1 = intent(
        target=target(target_version=1),
    )

    # Verification with before_observation that is unreadable:
    # target_version=None, target_version_readable=False.
    # The model validator will enforce that an unreadable target_version cannot
    # carry an observed value — this is the invariant we are exercising.
    before_obs = observed_state(
        target_version=None,
        target_version_readable=False,
        current_marker=None,
        current_marker_readable=False,
    )
    verification_unreadable = verification(
        before_observation=before_obs,
        after_observation=observed_state(
            target_version=1,
            current_marker="ok",
        ),
        target=target(target_version=1),
    )

    # The validator must NOT raise a ValueError about target_version mismatch:
    # an unreadable before_observation is not compared as a known value.
    # A successful call does not prove the precondition was observed or satisfied.
    validate_verification_binds_intent(
        verification=verification_unreadable,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )


# ---------------------------------------------------------------------------
# New: ObservedTargetState rejects internally contradictory unreadable state
# ---------------------------------------------------------------------------
def test_observation_unreadable_rejects_observed_value() -> None:
    """ObservedTargetState rejects internally contradictory unreadable state.

    An unreadable target_version must not carry an observed value. The model
    validator enforces this invariant: target_version_readable=False with a
    non-None target_version raises ValidationError.
    """
    with pytest.raises(ValidationError, match="unreadable target_version"):
        observed_state(
            target_version=1,
            target_version_readable=False,
        )

# ---------------------------------------------------------------------------
# Correction B.7: absent before_observation remains optional
# ---------------------------------------------------------------------------
def test_absent_before_observation_remains_optional() -> None:
    """Absent before_observation remains optional.

    Constructs a valid sealed verification with before_observation=None.
    The cross-record validator must return normally: absence of a before-observation
    does not make the record invalid, and it is not evidence that the
    target-version precondition succeeded — it merely means the verification
    record does not carry a supplemental before-observation.
    """
    # Approved intent with target_version=1
    intent_v1 = intent(
        target=target(target_version=1),
    )

    # Verification with before_observation explicitly absent (None).
    verification_no_before = verification(
        before_observation=None,
        after_observation=observed_state(
            target_version=1,
            current_marker="ok",
        ),
        target=target(target_version=1),
    )

    # The validator must accept the record even though before_observation is absent.
    # Absence is not evidence of precondition success; it only means the record
    # does not carry a supplemental before-observation.
    validate_verification_binds_intent(
        verification=verification_no_before,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )

# ---------------------------------------------------------------------------
# Correction B.8: legitimate post-operation version transition remains accepted
# (intent and verification.target both carry version 1; before_observation readable
#  target version = 1; after_observation target version = 2; approved postcondition
#  expects 2; validate_verification_binds_intent succeeds)
# ---------------------------------------------------------------------------
def test_legitimate_post_operation_version_transition_accepted() -> None:
    """Legitimate post-operation version transition remains accepted.

    The approved intent and verification.target both carry version 1;
    before_observation has a readable target_version=1 (matching the intent);
    after_observation.target_version=2 reflects a legitimate post-operation
    observation.  The approved postcondition expects version 2, and the validator
    must return normally — it checks after_observation against the approved
    postcondition, not by comparing it directly to the pre-dispatch version.
    """
    # Approved intent with target_version=1 and a post-version postcondition
    # expecting version 2 after the operation.
    intent_v1 = intent(
        expected_postconditions=(
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="current_marker",
                expected="ok",
            ),
            ExpectedPostcondition(
                postcondition_id="post-version",
                field="target_version",
                expected=2,
            ),
        ),
        target=target(target_version=1),
    )

    # Verification: verification.target.target_version=1 (matches intent),
    # before_observation readable target_version=1 (matches intent),
    # after_observation.target_version=2 (legitimate post-op change),
    # postcondition results consistent with the approved post-version expectation.
    verification_v1_obs2 = verification(
        before_observation=observed_state(
            target_version=1,
            target_version_readable=True,
            current_marker="old",
        ),
        after_observation=observed_state(
            target_version=2,
            current_marker="ok",
        ),
        required_postcondition_ids=("post-marker", "post-version"),
        checked_postcondition_ids=("post-marker", "post-version"),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        passed_postcondition_ids=("post-marker", "post-version"),
        failed_postcondition_ids=(),
        classification="SUCCEEDED",
    )

    # The validator must accept the legitimate post-operation version transition.
    # after_observation.target_version=2 is checked against the approved
    # post-condition, not by comparing it directly to the pre-dispatch version.
    validate_verification_binds_intent(
        verification=verification_v1_obs2,
        intent=intent_v1,
        execution_id="execution-1",
        attempt_id="attempt-1",
    )


# Correction A: simulation-only environment boundaries
# ---------------------------------------------------------------------------


def test_intent_rejects_non_simulation_targets() -> None:
    assert intent().target.environment == "simulation"
    for environment in ("staging", "production"):
        with pytest.raises(ValidationError):
            intent(target=target(environment=environment))


def test_approval_rejects_non_simulation_targets() -> None:
    assert approval().target.environment == "simulation"
    for environment in ("staging", "production"):
        with pytest.raises(ValidationError):
            approval(target=target(environment=environment))


def _registry_entry_payload() -> dict[str, Any]:
    return {
        "operation_id": "simulated.set_marker",
        "operation_version": 1,
        "parameters_schema_version": 1,
        "required_parameters": ("marker_value",),
        "target_type": "simulated_target",
        "allowed_environments": ("simulation",),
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
        "dispatch_timeout_ms": 5_000,
        "verification_timeout_ms": 10_000,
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
        "required_capabilities": (
            "operation_dispatcher",
            "target_reader",
            "verifier",
            "audit_appender",
        ),
    }


def test_registry_rejects_non_simulation_and_duplicate_environments() -> None:
    from services.incident_service import operation_registry as registry

    exact = registry.OperationRegistryEntry(**_registry_entry_payload())
    assert exact.allowed_environments == ("simulation",)
    for environments in (
        ("staging",),
        ("production",),
        ("simulation", "staging"),
        ("simulation", "production"),
        ("simulation", "simulation"),
    ):
        with pytest.raises(ValidationError):
            registry.OperationRegistryEntry(
                **{
                    **_registry_entry_payload(),
                    "allowed_environments": environments,
                }
            )


def test_broad_environment_type_still_supports_read_only_observation() -> None:
    # The restriction is placed on execution contracts, not on the Environment
    # vocabulary used by read-only observation and reference records.
    observed = ObservedTargetState(
        target_id="sim-target-1",
        environment="production",
        target_version=7,
        observed_at=T0,
    )
    assert observed.environment == "production"
    assert target(environment="production").environment == "production"


# ---------------------------------------------------------------------------
# Correction C: complete approval authorization binding
# ---------------------------------------------------------------------------


def _approval_with_actor(**overrides: Any) -> OperationApproval:
    actor_context = overrides.pop("actor_context", actor())
    decided_at = overrides.pop("decided_at", T0)
    return approval(
        approver=actor_context,
        authorization=approval_decision(
            actor=actor_context, decided_at=decided_at
        ),
        **overrides,
    )


def test_approval_requires_exact_policy_version() -> None:
    assert _approval_with_actor().policy_version == "0.28.1"
    with pytest.raises(ValidationError, match="policy_version"):
        _approval_with_actor(policy_version="0.28.2")


def test_approval_requires_complete_actor_context_equality() -> None:
    # Same actor_id, but every other identity-bearing field is compared too.
    variants = (
        actor(actor_type="service_principal"),
        actor(identity_provider="other.provider"),
        actor(roles=("admin",)),
        actor(authenticated_at=T0 - timedelta(minutes=1)),
        actor(authenticated_at=T0, expires_at=T1 + timedelta(minutes=1)),
    )
    for variant in variants:
        assert variant.actor_id == "operator-1"
        with pytest.raises(ValidationError):
            approval(authorization=approval_decision(actor=variant))


def test_approval_enforces_authenticate_decide_approve_ordering() -> None:
    late_actor = actor(authenticated_at=T1)
    with pytest.raises(ValidationError, match="authenticated no later"):
        _approval_with_actor(actor_context=late_actor)
    with pytest.raises(ValidationError, match="later than approved_at"):
        _approval_with_actor(decided_at=T1, approved_at=T0)


def test_approval_cannot_outlive_the_approver_actor_context() -> None:
    expiring = actor(authenticated_at=T0, expires_at=T0 + timedelta(minutes=10))
    with pytest.raises(ValidationError, match="predate actor expiry"):
        _approval_with_actor(
            actor_context=expiring,
            decided_at=T0 + timedelta(minutes=10),
            approved_at=T0 + timedelta(minutes=10),
            expires_at=T0 + timedelta(minutes=11),
        )
    with pytest.raises(ValidationError, match="outlive"):
        _approval_with_actor(
            actor_context=expiring,
            expires_at=T0 + timedelta(minutes=20),
        )


def test_approval_with_exact_actor_context_and_window_is_accepted() -> None:
    sealed = _approval_with_actor()
    assert sealed.approver == sealed.authorization.actor
    assert sealed.authorization.decided_at == sealed.approved_at
    assert sealed.expires_at > sealed.approved_at


# ---------------------------------------------------------------------------
# Correction B: bind verification to the approved intent and observation
# ---------------------------------------------------------------------------


def intent_with_two_postconditions(**overrides: Any) -> OperationIntent:
    payload: dict[str, Any] = {
        "expected_postconditions": (
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="current_marker",
                expected="ok",
            ),
            ExpectedPostcondition(
                postcondition_id="post-version",
                field="target_version",
                expected=2,
            ),
        ),
    }
    payload.update(overrides)
    return intent(**payload)


def bound_verification(
    approved: OperationIntent | None = None, **overrides: Any
) -> ExecutionVerification:
    approved = intent_with_two_postconditions() if approved is None else approved
    payload: dict[str, Any] = {
        "operation_id": approved.operation_id,
        "operation_version": approved.operation_version,
        "target": approved.target,
        "verifier_strategy_id": approved.verifier_strategy_id,
        "verifier_strategy_version": approved.verifier_strategy_version,
        "required_postcondition_ids": ("post-marker", "post-version"),
        "checked_postcondition_ids": ("post-marker", "post-version"),
        "passed_postcondition_ids": ("post-marker", "post-version"),
        "failed_postcondition_ids": (),
        "postcondition_results": (
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        "classification": "SUCCEEDED",
    }
    payload.update(overrides)
    return verification(**payload)


def bind(
    record: ExecutionVerification,
    approved: OperationIntent | None = None,
    *,
    execution_id: str = "execution-1",
    attempt_id: str = "attempt-1",
    reference: VerificationReference | None = None,
) -> None:
    validate_verification_binds_intent(
        verification=record,
        intent=intent_with_two_postconditions() if approved is None else approved,
        execution_id=execution_id,
        attempt_id=attempt_id,
        reference=reference,
    )


def test_verification_binds_to_the_exact_intent_and_observation() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(approved)
    # The approved pre-state target_version is 1 while the observed one is 2.
    assert approved.target.target_version == 1
    assert record.after_observation.target_version == 2
    bind(record, approved)
    bind(record, approved, reference=verification_reference_from(record))


def test_binding_rejects_another_execution_or_attempt() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(approved)
    with pytest.raises(ValueError, match="another execution"):
        bind(record, approved, execution_id="execution-2")
    with pytest.raises(ValueError, match="another attempt"):
        bind(record, approved, attempt_id="attempt-2")


def test_binding_rejects_operation_and_version_drift() -> None:
    approved = intent_with_two_postconditions()
    with pytest.raises(ValueError, match="operation_id"):
        bind(bound_verification(approved, operation_id="simulated.other"), approved)
    with pytest.raises(ValueError, match="operation_version"):
        bind(bound_verification(approved, operation_version=2), approved)


def test_binding_rejects_target_identity_and_environment_drift() -> None:
    approved = intent_with_two_postconditions()
    other_id = target(target_id="sim-target-2")
    record = bound_verification(
        approved,
        target=other_id,
        before_observation=None,
        after_observation=observed_state(target_id="sim-target-2"),
    )
    with pytest.raises(ValueError, match="target_id"):
        bind(record, approved)

    staging = target(environment="staging")
    record = bound_verification(
        approved,
        target=staging,
        before_observation=None,
        after_observation=observed_state(environment="staging"),
    )
    with pytest.raises(ValueError, match="environment"):
        bind(record, approved)

    record = bound_verification(
        approved, target=target(target_type="other_target")
    )
    with pytest.raises(ValueError, match="target_type"):
        bind(record, approved)


def test_binding_rejects_verifier_strategy_drift() -> None:
    approved = intent_with_two_postconditions()
    with pytest.raises(ValueError, match="strategy ID"):
        bind(
            bound_verification(approved, verifier_strategy_id="verifier.other"),
            approved,
        )
    with pytest.raises(ValueError, match="strategy version"):
        bind(
            bound_verification(approved, verifier_strategy_version=2), approved
        )


def test_binding_rejects_missing_extra_and_duplicate_postcondition_ids() -> None:
    approved = intent_with_two_postconditions()
    missing = bound_verification(
        approved,
        required_postcondition_ids=("post-marker",),
        checked_postcondition_ids=("post-marker",),
        passed_postcondition_ids=("post-marker",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
        ),
    )
    with pytest.raises(ValueError, match="approved set"):
        bind(missing, approved)

    extra = bound_verification(
        approved,
        required_postcondition_ids=(
            "post-marker",
            "post-version",
            "post-extra",
        ),
        checked_postcondition_ids=("post-marker", "post-version"),
        classification="UNKNOWN",
        inconclusive_reasons=("post-extra was not observed",),
    )
    with pytest.raises(ValueError, match="approved set"):
        bind(extra, approved)

    with pytest.raises(ValidationError, match="must be unique"):
        verification(required_postcondition_ids=("post-marker", "post-marker"))


def test_intent_rejects_duplicate_postcondition_ids_as_ambiguous() -> None:
    duplicate = ExpectedPostcondition(
        postcondition_id="post-marker", field="current_marker", expected="ok"
    )
    with pytest.raises(ValidationError, match="unique"):
        intent(expected_postconditions=(duplicate, duplicate))


def test_binding_rejects_ambiguous_duplicate_postcondition_field() -> None:
    ambiguous = intent(
        expected_postconditions=(
            ExpectedPostcondition(
                postcondition_id="post-marker-a",
                field="current_marker",
                expected="ok",
            ),
            ExpectedPostcondition(
                postcondition_id="post-marker-b",
                field="current_marker",
                expected="ok",
            ),
        ),
    )
    record = bound_verification(
        ambiguous,
        required_postcondition_ids=("post-marker-a", "post-marker-b"),
        checked_postcondition_ids=("post-marker-a", "post-marker-b"),
        passed_postcondition_ids=("post-marker-a", "post-marker-b"),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker-a",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-marker-b",
                status="SATISFIED",
                observed_value="ok",
            ),
        ),
    )
    with pytest.raises(ValueError, match="ambiguous duplicate"):
        bind(record, ambiguous)


def test_binding_rejects_wrong_field_and_expected_mapping() -> None:
    approved = intent_with_two_postconditions()
    remapped = intent(
        expected_postconditions=(
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="target_version",
                expected=2,
            ),
            ExpectedPostcondition(
                postcondition_id="post-version",
                field="current_marker",
                expected="ok",
            ),
        ),
    )
    with pytest.raises(ValueError, match="observed_value contradicts"):
        bind(bound_verification(remapped), remapped)

    other_expected = intent(
        expected_postconditions=(
            ExpectedPostcondition(
                postcondition_id="post-marker",
                field="current_marker",
                expected="different",
            ),
            ExpectedPostcondition(
                postcondition_id="post-version",
                field="target_version",
                expected=2,
            ),
        ),
    )
    with pytest.raises(ValueError, match="equals comparison"):
        bind(bound_verification(other_expected), other_expected)
    assert approved.expected_postconditions != other_expected.expected_postconditions


def test_binding_rejects_observed_value_contradicting_observation() -> None:
    approved = intent_with_two_postconditions()
    # Status is correct for the actual version (3 != 2) but the claimed value is
    # the approved one, not what was observed.
    record = bound_verification(
        approved,
        after_observation=observed_state(target_version=3),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=("post-version",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
                observed_value=2,
            ),
        ),
        classification="PARTIAL",
    )
    with pytest.raises(ValueError, match="observed_value contradicts"):
        bind(record, approved)

    # Same for the marker: a claimed value the observation does not contain.
    record = bound_verification(
        approved,
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="other",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
    )
    with pytest.raises(ValueError, match="observed_value contradicts"):
        bind(record, approved)


def test_binding_rejects_false_classifications() -> None:
    approved = intent_with_two_postconditions()

    # False SUCCEEDED: every result claims success, but the target holds another
    # marker. A recomputed hash over that claim is still rejected.
    false_succeeded = bound_verification(
        approved, after_observation=observed_state(current_marker="spoofed")
    )
    with pytest.raises(ValueError, match="equals comparison"):
        bind(false_succeeded, approved)

    # False FAILED: the observation actually matches the approved expectation.
    false_failed = bound_verification(
        approved,
        passed_postcondition_ids=(),
        failed_postcondition_ids=("post-marker", "post-version"),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="NOT_SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
                observed_value=2,
            ),
        ),
        classification="FAILED",
    )
    with pytest.raises(ValueError, match="equals comparison"):
        bind(false_failed, approved)

    # False PARTIAL: both postconditions hold, so nothing failed.
    false_partial = bound_verification(
        approved,
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=("post-version",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
                observed_value=2,
            ),
        ),
        classification="PARTIAL",
    )
    with pytest.raises(ValueError, match="equals comparison"):
        bind(false_partial, approved)


def test_binding_accepts_a_real_mixed_partial() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(
        approved,
        after_observation=observed_state(target_version=3),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=("post-version",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
                observed_value=3,
            ),
        ),
        classification="PARTIAL",
    )
    bind(record, approved)


def test_inconclusive_reads_are_unknown_not_false_failures() -> None:
    approved = intent_with_two_postconditions()
    target_unreadable = bound_verification(
        approved,
        after_observation=observed_state(
            target_version=None, target_version_readable=False
        ),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=(),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version", status="INCONCLUSIVE"
            ),
        ),
        classification="UNKNOWN",
        inconclusive_reasons=("target version could not be read",),
    )
    bind(target_unreadable, approved)

    marker_unreadable = bound_verification(
        approved,
        after_observation=observed_state(
            current_marker=None, current_marker_readable=False
        ),
        passed_postcondition_ids=("post-version",),
        failed_postcondition_ids=(),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker", status="INCONCLUSIVE"
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        classification="UNKNOWN",
        inconclusive_reasons=("target marker could not be read",),
    )
    bind(marker_unreadable, approved)


def test_an_unreadable_field_cannot_be_reported_as_a_known_failure() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(
        approved,
        after_observation=observed_state(
            target_version=None, target_version_readable=False
        ),
        passed_postcondition_ids=("post-marker",),
        failed_postcondition_ids=("post-version",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="SATISFIED",
                observed_value="ok",
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="NOT_SATISFIED",
            ),
        ),
        classification="PARTIAL",
    )
    with pytest.raises(ValueError, match="INCONCLUSIVE"):
        bind(record, approved)


def test_known_absent_marker_is_a_real_result_not_inconclusive() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(
        approved,
        after_observation=observed_state(current_marker=None),
        passed_postcondition_ids=("post-version",),
        failed_postcondition_ids=("post-marker",),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker",
                status="NOT_SATISFIED",
                observed_value=None,
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        classification="PARTIAL",
    )
    bind(record, approved)

    # The same readable-but-absent marker cannot be called inconclusive.
    mislabeled = bound_verification(
        approved,
        after_observation=observed_state(current_marker=None),
        passed_postcondition_ids=("post-version",),
        failed_postcondition_ids=(),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker", status="INCONCLUSIVE"
            ),
            PostconditionResult(
                postcondition_id="post-version",
                status="SATISFIED",
                observed_value=2,
            ),
        ),
        classification="UNKNOWN",
        inconclusive_reasons=("marker absent",),
    )
    with pytest.raises(ValueError, match="equals comparison"):
        bind(mislabeled, approved)


def test_binding_enforces_the_reference_derived_from_the_verification() -> None:
    approved = intent_with_two_postconditions()
    record = bound_verification(approved)
    bind(record, approved, reference=verification_reference_from(record))
    with pytest.raises(ValueError, match="reference"):
        bind(
            record,
            approved,
            reference=verification_reference(
                record, verification_sha256="0" * 64
            ),
        )
    with pytest.raises(ValueError, match="reference"):
        bind(
            record,
            approved,
            reference=verification_reference(record, classification="PARTIAL"),
        )


# ---------------------------------------------------------------------------
# Correction D: UNKNOWN must not carry contradictory verification evidence
# ---------------------------------------------------------------------------


def unknown_verification() -> ExecutionVerification:
    return verification(
        classification="UNKNOWN",
        passed_postcondition_ids=(),
        failed_postcondition_ids=(),
        postcondition_results=(
            PostconditionResult(
                postcondition_id="post-marker", status="INCONCLUSIVE"
            ),
        ),
        inconclusive_reasons=("target could not be read",),
    )


def terminal_execution(**overrides: Any) -> ExecutionRecord:
    payload: dict[str, Any] = {
        "phase": "TERMINAL",
        "execution_version": 4,
        "updated_at": T1,
    }
    payload.update(overrides)
    return execution_record(**payload)


UNKNOWN_OUTCOME_FACTORIES = (
    ("outcome_record", outcome_record),
    ("execution_record", terminal_execution),
)


@pytest.mark.parametrize("name,factory", UNKNOWN_OUTCOME_FACTORIES)
@pytest.mark.parametrize(
    "outcome,reference_factory",
    [
        ("SUCCEEDED", verification_reference),
        ("FAILED", verification_reference),
        ("PARTIAL", verification_reference),
    ],
)
def test_unknown_outcome_rejects_a_verified_reference(
    name: str,
    factory: Callable[..., Any],
    outcome: str,
    reference_factory: Callable[..., Any],
) -> None:
    reference = reference_factory(classification=outcome)
    assert reference.classification == outcome
    with pytest.raises(ValidationError, match="classified"):
        factory(
            outcome="UNKNOWN",
            attempt_id="attempt-1",
            verification_reference=reference,
        )


@pytest.mark.parametrize("name,factory", UNKNOWN_OUTCOME_FACTORIES)
def test_unknown_outcome_accepts_only_matching_unknown_evidence(
    name: str, factory: Callable[..., Any]
) -> None:
    no_reference = factory(
        outcome="UNKNOWN", attempt_id="attempt-1", verification_reference=None
    )
    assert no_reference.outcome == "UNKNOWN"

    matching = factory(
        outcome="UNKNOWN",
        attempt_id="attempt-1",
        verification_reference=verification_reference_from(
            unknown_verification()
        ),
    )
    assert matching.verification_reference is not None
    assert matching.verification_reference.classification == "UNKNOWN"


def test_unknown_outcome_rejects_reference_for_another_execution() -> None:
    reference = verification_reference(
        unknown_verification(), execution_id="execution-2"
    )
    with pytest.raises(ValidationError, match="another execution"):
        outcome_record(
            outcome="UNKNOWN",
            attempt_id="attempt-1",
            verification_reference=reference,
        )


def test_unknown_outcome_rejects_reference_for_another_attempt() -> None:
    reference = verification_reference(
        unknown_verification(), attempt_id="attempt-2"
    )
    with pytest.raises(ValidationError, match="another attempt"):
        terminal_execution(
            outcome="UNKNOWN",
            attempt_id="attempt-1",
            verification_reference=reference,
        )


@pytest.mark.parametrize("name,factory", UNKNOWN_OUTCOME_FACTORIES)
def test_unknown_outcome_still_requires_a_committed_attempt(
    name: str, factory: Callable[..., Any]
) -> None:
    with pytest.raises(ValidationError, match="attempt marker"):
        factory(outcome="UNKNOWN", attempt_id=None, verification_reference=None)


@pytest.mark.parametrize("name,factory", UNKNOWN_OUTCOME_FACTORIES)
def test_unknown_outcome_cannot_be_rewritten(
    name: str, factory: Callable[..., Any]
) -> None:
    record = factory(
        outcome="UNKNOWN", attempt_id="attempt-1", verification_reference=None
    )
    with pytest.raises(ValidationError):
        record.outcome = "SUCCEEDED"
    tampered = _model_kwargs(record)
    tampered["outcome"] = "SUCCEEDED"
    with pytest.raises(ValidationError):
        type(record)(**tampered)


# ---------------------------------------------------------------------------
# Correction E: deeply immutable audit details
# ---------------------------------------------------------------------------


def test_audit_details_are_a_sorted_immutable_tuple() -> None:
    event = audit_event(details={"b_second": 2, "a_first": 1})
    assert event.details == (("a_first", 1), ("b_second", 2))
    assert isinstance(event.details, tuple)
    with pytest.raises(TypeError):
        event.details[0] = ("a_first", 2)
    with pytest.raises(ValidationError):
        event.event_sha256 = "0" * 64


def test_audit_details_accept_tuple_input_and_sort_deterministically() -> None:
    event = audit_event(details=(("b_second", 2), ("a_first", 1)))
    assert event.details == (("a_first", 1), ("b_second", 2))


def test_audit_details_reject_duplicate_and_malformed_entries() -> None:
    for details in (
        (("a_first", 1), ("a_first", 2)),
        (("a_first",),),
        (("a_first", 1, 2),),
        (("a_first", 1), "b_second"),
        (("a_first", 1), (2, 2)),
    ):
        # The sealing path normalizes details before Pydantic runs, so a
        # malformed sequence is a plain fail-closed ValueError.
        with pytest.raises(ValueError):
            audit_event(details=details)


def test_audit_detail_keys_are_validated_not_silently_normalized() -> None:
    for key in ("BadKey", "bad key", "bad-key", "cl\u00e9", "", "9leading"):
        with pytest.raises(ValidationError):
            audit_event(details={key: 1})
    for key in ("token", "api_key", "authorization_header", "password"):
        with pytest.raises(ValidationError):
            audit_event(details={key: 1})


def test_audit_detail_values_reject_nested_structures() -> None:
    for value in (["nested"], {"nested": 1}, None):
        with pytest.raises(ValidationError):
            audit_event(details={"note": value})
    # Binary floating point is not canonicalizable for any sealed contract.
    with pytest.raises(ValueError):
        audit_event(details={"note": 1.5})


def test_audit_detail_hash_is_order_independent_and_content_sensitive() -> None:
    first = audit_event(details={"a_first": 1, "b_second": True})
    second = audit_event(details={"b_second": True, "a_first": 1})
    assert first.event_sha256 == second.event_sha256
    changed = audit_event(details={"a_first": 2, "b_second": True})
    assert changed.event_sha256 != first.event_sha256


def test_audit_hash_check_runs_for_empty_and_non_empty_details() -> None:
    for details in ({}, {"a_first": 1}):
        event = audit_event(details=details)
        assert len(event.event_sha256) == 64
        tampered = _model_kwargs(event)
        tampered["event_sha256"] = "0" * 64
        with pytest.raises(ValidationError):
            AuditEvent(**tampered)


# ---------------------------------------------------------------------------
# Correction 8.2: target version belongs in the execution idempotency key
# ---------------------------------------------------------------------------


def test_execution_idempotency_key_includes_target_version() -> None:
    base = idempotency_key()
    bumped = idempotency_key(target=target(target_version=2))
    assert base.key_sha256 != bumped.key_sha256
    assert base.key_sha256 == idempotency_key().key_sha256


def test_execution_idempotency_key_covers_every_immutable_intent_field() -> None:
    base = idempotency_key()
    variants = (
        idempotency_key(execution_id="execution-2"),
        idempotency_key(approval_id="approval-2"),
        idempotency_key(operation_id="simulated.other"),
        idempotency_key(operation_version=2),
        idempotency_key(target=target(target_type="other_target")),
        idempotency_key(target=target(target_id="sim-target-2")),
        idempotency_key(target=target(environment="staging")),
        idempotency_key(target=target(target_version=2)),
        idempotency_key(
            canonical_parameters_sha256=compute_parameters_sha256(
                parameters(values={"marker_value": "different"})
            )
        ),
    )
    digests = {variant.key_sha256 for variant in variants}
    assert base.key_sha256 not in digests
    assert len(digests) == len(variants)


def test_execution_idempotency_helper_takes_no_attempt_metadata() -> None:
    import inspect

    from services.incident_service.execution_contracts import (
        execution_idempotency_key_sha256,
    )

    parameters = set(inspect.signature(execution_idempotency_key_sha256).parameters)
    assert parameters == {
        "execution_id",
        "approval_id",
        "operation_id",
        "operation_version",
        "target",
        "canonical_parameters_sha256",
    }
    for forbidden in (
        "attempt_id",
        "lease_id",
        "worker_id",
        "retry_count",
        "attempted_at",
    ):
        assert forbidden not in parameters


# ---------------------------------------------------------------------------
# Correction 8.3: typed audit provenance
# ---------------------------------------------------------------------------


def test_audit_provenance_fields_accept_valid_typed_values() -> None:
    event = audit_event(
        operation_id="simulated.set_marker",
        operation_version=1,
        verifier_strategy_id="verifier.simulated.marker",
        verifier_strategy_version=1,
        source_snapshot_id="snapshot-1",
        source_snapshot_sha256="d" * 64,
        source_digests=digests(),
        fencing_token=3,
        request_idempotency_key_sha256="1" * 64,
        execution_idempotency_key_sha256="2" * 64,
    )
    assert event.fencing_token == 3
    assert event.operation_version == 1
    assert event.source_digests is not None


def test_audit_fencing_token_is_bounded_and_typed() -> None:
    for token in (-1, INT_BOUND + 1):
        with pytest.raises(ValidationError):
            audit_event(fencing_token=token)
    with pytest.raises(ValidationError):
        audit_event(fencing_token="3")
    with pytest.raises(ValidationError):
        audit_event(fencing_token=3, execution_id=None)


def test_audit_provenance_digest_fields_reject_raw_values() -> None:
    for field_name in (
        "source_snapshot_sha256",
        "request_idempotency_key_sha256",
        "execution_idempotency_key_sha256",
    ):
        with pytest.raises(ValidationError):
            audit_event(
                source_snapshot_id="snapshot-1",
                **{field_name: "raw-client-key"},
            )
        with pytest.raises(ValidationError):
            audit_event(
                source_snapshot_id="snapshot-1",
                **{field_name: "G" * 64},
            )


def test_audit_provenance_pairs_must_be_complete() -> None:
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(operation_id="simulated.set_marker")
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(operation_version=1)
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(verifier_strategy_id="verifier.simulated.marker")
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(verifier_strategy_version=1)
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(source_snapshot_id="snapshot-1")
    with pytest.raises(ValidationError, match="appear together"):
        audit_event(source_snapshot_sha256="d" * 64)
    with pytest.raises(ValidationError, match="require a source snapshot"):
        audit_event(source_digests=digests())


def test_audit_event_hash_covers_every_new_provenance_field() -> None:
    base = audit_event()
    variants = (
        audit_event(operation_id="simulated.set_marker", operation_version=1),
        audit_event(
            verifier_strategy_id="verifier.simulated.marker",
            verifier_strategy_version=1,
        ),
        audit_event(
            source_snapshot_id="snapshot-1",
            source_snapshot_sha256="d" * 64,
        ),
        audit_event(
            source_snapshot_id="snapshot-1",
            source_snapshot_sha256="d" * 64,
            source_digests=digests(),
        ),
        audit_event(fencing_token=1),
        audit_event(request_idempotency_key_sha256="1" * 64),
        audit_event(execution_idempotency_key_sha256="2" * 64),
    )
    observed = {variant.event_sha256 for variant in variants}
    assert base.event_sha256 not in observed
    assert len(observed) == len(variants)
