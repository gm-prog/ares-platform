"""Phase 0.28.1 strict, versioned controlled-execution contracts.

These contracts describe a *future* capability. Phase 0.28.1 defines shapes
only: nothing here executes an operation, reaches a target, reads a database,
or authorizes real-world change. Unknown fields, unsupported versions, invalid
enum values, non-finite numbers, malformed hashes, and unbounded values fail
closed at validation time.

Trust boundaries encoded here:

* a source-snapshot reference is produced by ARES (``hashes_computed_by`` is
  fixed to ``"server"``); a client hash is only a *claim* to compare
  (``claim_source`` is fixed to ``"client"``) and never authoritative;
* actor identity comes from :class:`ActorContext` supplied by a trusted
  identity provider, never from a request field;
* an approval binds one reserved execution ID and the complete immutable
  operation intent, including exact policy and verifier versions;
* a terminal execution outcome is immutable, and reconciliation is a separate
  record that can never rewrite it.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BeforeValidator,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StringConstraints,
    model_validator,
)
from pydantic.fields import PydanticUndefined

from .execution_canonical import canonical_contract_sha256, canonical_sha256
from .schemas import IncidentStatus, StrictModel

# ---------------------------------------------------------------------------
# Bounded vocabulary and constants
# ---------------------------------------------------------------------------

#: Only contract version this milestone understands. A newer version is rejected
#: rather than guessed at.
EXECUTION_CONTRACT_VERSION = 1

MAX_IDENTIFIER_LENGTH = 200
MAX_OPERATION_ID_LENGTH = 100
MAX_POLICY_VERSION_LENGTH = 64
MAX_MARKER_LENGTH = 200
MAX_PARAMETERS = 32
MAX_PARAMETER_NAME_LENGTH = 64
MAX_PARAMETER_STRING_LENGTH = 500
MAX_PRECONDITIONS = 16
MAX_POSTCONDITIONS = 16
MAX_ROLES = 16
MAX_AUDIT_DETAILS = 16
MAX_AUDIT_DETAIL_LENGTH = 300
MAX_INCONCLUSIVE_REASONS = 16
MAX_RECONCILIATION_OBSERVATIONS = 32
MAX_REFERENCE_LENGTH = 200
MAX_IDEMPOTENCY_KEY_LENGTH = 512

#: Operation-defining integers stay inside the exactly-representable range.
INT_BOUND = 2**53

#: Registered operation IDs are code-defined lowercase tokens, never free text.
OperationId = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=MAX_OPERATION_ID_LENGTH,
        pattern=r"^[a-z][a-z0-9_.-]{0,99}$",
    ),
]
PolicyVersion = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=MAX_POLICY_VERSION_LENGTH,
        pattern=r"^[0-9][0-9A-Za-z._-]{0,63}$",
    ),
]
Identifier = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=1,
        max_length=MAX_IDENTIFIER_LENGTH,
        pattern=r"^[^\s]+$",
    ),
]


def _reject_blank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return value


BoundedText = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=MAX_REFERENCE_LENGTH),
    AfterValidator(_reject_blank),
]
MarkerValue = Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=MAX_MARKER_LENGTH),
    AfterValidator(_reject_blank),
]
Sha256Hex = Annotated[
    str,
    StringConstraints(
        strict=True,
        min_length=64,
        max_length=64,
        pattern=r"^[0-9a-f]{64}$",
    ),
]


def _reject_implicit_timestamp(value: object) -> object:
    """Reject numeric Unix timestamps; only datetimes or ISO 8601 strings."""
    if isinstance(value, (datetime, str)):
        return value
    raise ValueError(
        "timestamps must be timezone-aware datetimes or ISO 8601 strings, "
        f"not {type(value).__name__}"
    )


AwareTimestamp = Annotated[
    AwareDatetime, BeforeValidator(_reject_implicit_timestamp)
]
StateToken = Annotated[
    str,
    StringConstraints(
        strict=True, min_length=1, max_length=64, pattern=r"^[A-Z][A-Z0-9_]*$"
    ),
]

ProposalStatus = Literal[
    "PROPOSED",
    "AWAITING_APPROVAL",
    "APPROVED",
    "BLOCKED",
    "CANCELLED",
]
ExecutionPhase = Literal["PREFLIGHT", "EXECUTING", "VERIFYING", "TERMINAL"]
ExecutionOutcome = Literal[
    "SUCCEEDED",
    "FAILED",
    "PARTIAL",
    "BLOCKED",
    "CANCELLED",
    "UNKNOWN",
]
#: A verifier can never produce BLOCKED or CANCELLED: those are pre-attempt or
#: authorization concepts, not observations of target state.
VerificationClassification = Literal["SUCCEEDED", "FAILED", "PARTIAL", "UNKNOWN"]
ReconciliationPhase = Literal["PENDING", "IN_PROGRESS", "COMPLETED"]
ReconciliationResolution = Literal[
    "APPLIED", "NOT_APPLIED", "PARTIAL", "INCONCLUSIVE"
]
Environment = Literal["simulation", "staging", "production"]
ActorType = Literal["human_operator", "service_principal", "test_identity"]
AttemptStatus = Literal["MARKED"]
MaterialIncidentField = Literal[
    "incident_id",
    "incident_version",
    "incident_status",
    "severity",
    "service_name",
    "trigger_alert_id",
    "environment",
    "target_id",
    "target_version",
    "target_current_marker",
]
PreconditionField = Literal[
    "target_id",
    "target_version",
    "current_marker",
    "incident_version",
    "incident_status",
]
PostconditionField = Literal["target_version", "current_marker"]
CapabilityName = Literal[
    "identity_provider",
    "operation_dispatcher",
    "target_reader",
    "verifier",
    "audit_appender",
    "reconciliation_store",
]
OperationScope = Literal["proposal", "approval", "execution", "reconciliation"]
AuthorizationDecisionType = Literal[
    "APPROVAL_AUTHORIZATION", "DISPATCH_AUTHORIZATION"
]
AuthorizationReasonCode = Literal[
    "APPROVED_POLICY_PERMITS",
    "DENIED_IDENTITY_PROVIDER_UNAVAILABLE",
    "DENIED_TRUSTED_ACTOR_MISSING",
    "DENIED_ACTOR_CONTEXT_INVALID",
    "DENIED_ACTOR_NOT_PERMITTED",
    "DENIED_POLICY_VERSION_MISMATCH",
    "DENIED_APPROVAL_EXPIRED",
    "DENIED_APPROVAL_CONSUMED",
    "DENIED_APPROVAL_BINDING_MISMATCH",
    "DENIED_OPERATION_NOT_REGISTERED",
    "DENIED_TARGET_NOT_ALLOWED",
    "DENIED_PRECONDITION_UNSATISFIED",
    "DENIED_CONFLICTING_EXECUTION",
    "DENIED_SIMULATION_PROFILE_REQUIRED",
    "DENIED_VERIFIER_UNAVAILABLE",
]

#: Bounded, stable error codes. Arbitrary exception text and tracebacks are not
#: part of this vocabulary and cannot be stored in a domain error record.
ExecutionErrorCode = Literal[
    "IDENTITY_PROVIDER_UNAVAILABLE",
    "TRUSTED_ACTOR_MISSING",
    "ACTOR_CONTEXT_INVALID",
    "APPROVAL_AUTHORIZATION_DENIED",
    "APPROVAL_REPLAY_REJECTED",
    "APPROVAL_EXPIRED",
    "APPROVAL_ALREADY_CONSUMED",
    "PROPOSAL_HASH_MISMATCH",
    "SOURCE_HASH_MISMATCH",
    "POLICY_VERSION_MISMATCH",
    "POLICY_DENIED",
    "UNSUPPORTED_OPERATION",
    "UNSUPPORTED_CONTRACT_VERSION",
    "INVALID_OPERATION_PARAMETERS",
    "PREFLIGHT_TARGET_UNAVAILABLE",
    "PREFLIGHT_CONFLICT",
    "PREFLIGHT_TARGET_STALE",
    "CANCELLATION_AFTER_ATTEMPT",
    "ATTEMPT_MARKER_MISSING",
    "DISPATCH_RESULT_MISSING",
    "TARGET_UNREADABLE",
    "VERIFICATION_INCONCLUSIVE",
    "STALE_WORKER_REJECTED",
    "EXECUTION_TERMINAL",
    "RECONCILIATION_NOT_ALLOWED",
    "SIMULATION_PROFILE_REQUIRED",
    "IDEMPOTENCY_KEY_CONFLICT",
    "IDEMPOTENCY_KEY_EXPIRED",
    "CAPABILITY_UNAVAILABLE",
    "INTERNAL_CONTRACT_ERROR",
]

AuditEventType = Literal[
    "proposal_created",
    "proposal_blocked",
    "source_snapshot_reconstructed",
    "source_snapshot_validated",
    "approval_recorded",
    "approval_rejected",
    "approval_consumed",
    "identity_provider_unavailable",
    "trusted_actor_missing",
    "actor_context_invalid",
    "approval_authorization_denied",
    "approval_replay_rejected",
    "approval_authorization_recorded",
    "dispatch_authorization_recorded",
    "dispatch_authorization_denied",
    "policy_decision_recorded",
    "preflight_started",
    "preflight_passed",
    "preflight_blocked",
    "lease_acquired",
    "lease_renewed",
    "lease_expired",
    "lease_released",
    "attempt_authorized_and_marked",
    "dispatch_intent_recorded",
    "dispatch_return_observed",
    "dispatch_error_observed",
    "dispatch_result_missing_on_recovery",
    "verification_started",
    "verification_completed",
    "verification_inconclusive",
    "execution_outcome_classified",
    "reconciliation_started",
    "reconciliation_observed",
    "reconciliation_resolved",
    "reconciliation_inconclusive",
    "request_idempotency_replay",
    "request_idempotency_conflict",
    "stale_worker_write_rejected",
    "cancellation_denied_after_attempt",
    "idempotency_tombstone_replay",
    "idempotency_expired_key_conflict",
    "execution_idempotency_key_derived",
]

#: Phase 0.28 operations are simulation-only. Any other profile is rejected.
ExecutionProfile = Literal["simulation_only"]

#: Minimum material incident state a Phase 0.28 simulated operation must declare.
PHASE_028_MINIMUM_MATERIAL_FIELDS = frozenset(
    {
        "incident_id",
        "incident_version",
        "incident_status",
        "service_name",
        "environment",
        "target_id",
        "target_version",
        "target_current_marker",
    }
)

_SENSITIVE_DETAIL_KEY_TOKENS = (
    "token",
    "secret",
    "password",
    "credential",
    "apikey",
    "api_key",
    "private_key",
    "authorization",
    "cookie",
    "session",
)

#: Operation-defining quantities: bounded integers or bounded strings. Binary
#: floating point is never permitted in a hashed operation contract.
ParameterValue = Annotated[
    StrictInt, Field(ge=-INT_BOUND, le=INT_BOUND)
] | Annotated[
    str,
    StringConstraints(
        strict=True, min_length=1, max_length=MAX_PARAMETER_STRING_LENGTH
    ),
]
AuditDetailValue = Annotated[
    StrictInt, Field(ge=-INT_BOUND, le=INT_BOUND)
] | StrictBool | Annotated[
    str,
    StringConstraints(strict=True, min_length=1, max_length=MAX_AUDIT_DETAIL_LENGTH),
]


class VersionedContract(StrictModel):
    """Every Phase 0.28 contract carries the one supported contract version."""

    contract_version: Literal[1] = EXECUTION_CONTRACT_VERSION


class ImmutableContract(VersionedContract):
    """A validated, immutable record: field reassignment is rejected."""

    model_config = ConfigDict(
        extra="forbid",
        allow_inf_nan=False,
        frozen=True,
    )


# ---------------------------------------------------------------------------
# Hash helpers and domain-separated sealing
# ---------------------------------------------------------------------------

_PARAMETERS_RECORD_TYPE = "operation-parameters"
_PROPOSAL_RECORD_TYPE = "operation-proposal"
_VERIFICATION_RECORD_TYPE = "execution-verification"
_AUDIT_RECORD_TYPE = "execution-audit-event"
_EXECUTION_IDEMPOTENCY_RECORD_TYPE = "execution-idempotency-key"
_REQUEST_IDEMPOTENCY_RECORD_TYPE = "request-idempotency-key"


def _assert_contract_hash(
    model: ImmutableContract, *, hash_field: str, record_type: str
) -> None:
    expected = canonical_contract_sha256(
        model, record_type=record_type, exclude=(hash_field,)
    )
    if getattr(model, hash_field) != expected:
        raise ValueError(
            f"{hash_field} does not match the canonical {record_type} content"
        )


def _seal_contract(
    model_class: type[ImmutableContract],
    payload: dict[str, Any],
    *,
    hash_field: str,
    record_type: str,
) -> Any:
    # Materialize every contract default before hashing. Required fields absent
    # from the payload are omitted; the subsequent validation rejects them.
    body: dict[str, Any] = {}
    for name, field_info in model_class.model_fields.items():
        if name == hash_field:
            continue
        if name in payload:
            body[name] = payload[name]
        elif field_info.default_factory is not None:
            body[name] = field_info.default_factory()
        elif field_info.default is not PydanticUndefined:
            body[name] = field_info.default
    digest = canonical_sha256(
        body,
        record_type=record_type,
        contract_version=body.get(
            "contract_version", EXECUTION_CONTRACT_VERSION
        ),
    )
    return model_class(**payload, **{hash_field: digest})


# ---------------------------------------------------------------------------
# Source snapshots: server-computed hashes versus untrusted client claims
# ---------------------------------------------------------------------------


class SourceSnapshotDigests(ImmutableContract):
    """Digest set for the exact source versions a proposal binds.

    Every source keeps its own declared format version; Phase 0.28.1 does not
    reserialize or re-hash Phase 0.25-0.27 artifacts.
    """

    evidence_format_version: Literal[1]
    investigation_format_version: Literal[1]
    remediation_plan_format_version: Literal[1]
    evidence_sha256: Sha256Hex
    investigation_sha256: Sha256Hex
    remediation_plan_sha256: Sha256Hex


class SourceSnapshotReference(ImmutableContract):
    """An immutable ARES-reconstructed source snapshot reference.

    ``hashes_computed_by`` is fixed to ``"server"``. ``source_snapshot_sha256``
    is computed by server-side provenance code over the canonical snapshot
    record (bodies and digest set); in this milestone the record shape is
    defined but neither reconstruction nor persistence exists.
    """

    snapshot_id: Identifier
    incident_id: Identifier
    incident_version: StrictInt = Field(ge=0, le=INT_BOUND)
    incident_status: IncidentStatus
    digests: SourceSnapshotDigests
    source_snapshot_sha256: Sha256Hex
    captured_at: AwareTimestamp
    hashes_computed_by: Literal["server"] = "server"


class SourceHashClaim(ImmutableContract):
    """Untrusted client-supplied digest claims, compared only after rebuild.

    The claim cannot declare itself authoritative and cannot carry incident
    state that the server did not reconstruct.
    """

    incident_id: Identifier
    evidence_sha256: Sha256Hex | None = None
    investigation_sha256: Sha256Hex | None = None
    remediation_plan_sha256: Sha256Hex | None = None
    claim_source: Literal["client"] = "client"

    @model_validator(mode="after")
    def _require_at_least_one_claim(self) -> SourceHashClaim:
        if (
            self.evidence_sha256 is None
            and self.investigation_sha256 is None
            and self.remediation_plan_sha256 is None
        ):
            raise ValueError("a hash claim must carry at least one digest")
        return self


def hash_claim_conflicts(
    *, server: SourceSnapshotReference, claim: SourceHashClaim
) -> tuple[str, ...]:
    """Compare client claims with server values; never promote a claim.

    Returns the conflicted field names, empty when every supplied claim matches.
    A non-empty result must be treated as a fail-closed conflict by callers.
    """
    conflicts: list[str] = []
    if claim.incident_id != server.incident_id:
        conflicts.append("incident_id")
    for field_name in (
        "evidence_sha256",
        "investigation_sha256",
        "remediation_plan_sha256",
    ):
        claimed = getattr(claim, field_name)
        if claimed is not None and claimed != getattr(server.digests, field_name):
            conflicts.append(field_name)
    return tuple(conflicts)


# ---------------------------------------------------------------------------
# Identity
# ---------------------------------------------------------------------------


class ActorContext(ImmutableContract):
    """A trusted actor, supplied by an identity provider, never by a request.

    ``authenticated`` and ``identity_source`` are fixed: an unauthenticated or
    self-asserted context cannot be represented. A test-only provider may
    construct ``actor_type="test_identity"`` in an isolated harness.
    """

    actor_id: Identifier
    actor_type: ActorType
    identity_provider: Identifier
    identity_source: Literal["trusted_identity_provider"] = (
        "trusted_identity_provider"
    )
    authenticated: Literal[True] = True
    roles: tuple[Identifier, ...] = Field(
        default_factory=tuple, max_length=MAX_ROLES
    )
    authenticated_at: AwareTimestamp
    expires_at: AwareTimestamp | None = None

    @model_validator(mode="after")
    def _validate_validity_window(self) -> ActorContext:
        if self.expires_at is not None and self.expires_at <= self.authenticated_at:
            raise ValueError("actor context must expire after authentication")
        return self


# ---------------------------------------------------------------------------
# Operation intent, parameters, and prerequisites
# ---------------------------------------------------------------------------


def _is_parameter_name(value: str) -> bool:
    if not value or len(value) > MAX_PARAMETER_NAME_LENGTH:
        return False
    first = value[0]
    if not (first.isascii() and first.islower()):
        return False
    return all(
        character.isascii()
        and (character.islower() or character.isdigit() or character == "_")
        for character in value
    )


class OperationTarget(ImmutableContract):
    """Exact target identity and environment bound by a proposal and approval."""

    target_type: Identifier
    target_id: Identifier
    environment: Environment
    target_version: StrictInt = Field(ge=0, le=INT_BOUND)


ParameterName = Annotated[
    str,
    StringConstraints(
        strict=True, min_length=1, max_length=MAX_PARAMETER_NAME_LENGTH
    ),
]


def _freeze_parameter_values(value: object) -> object:
    """Materialize a mapping as sorted immutable pairs for a stable hash."""
    if isinstance(value, Mapping):
        try:
            return tuple(sorted(value.items()))
        except TypeError as exc:
            raise ValueError(
                "operation parameter names must be sortable strings"
            ) from exc
    return value


class OperationParameters(ImmutableContract):
    """Typed operation parameters: bounded scalars, no binary floats.

    ``values`` is a sorted tuple of ``(name, value)`` pairs, so the record is
    deeply immutable and the canonical hash cannot depend on mapping insertion
    order.
    """

    parameters_schema_version: Literal[1] = 1
    values: Annotated[
        tuple[tuple[ParameterName, ParameterValue], ...],
        BeforeValidator(_freeze_parameter_values),
        Field(min_length=1, max_length=MAX_PARAMETERS),
    ]

    @model_validator(mode="after")
    def _validate_parameter_names(self) -> OperationParameters:
        names = [name for name, _value in self.values]
        if len(set(names)) != len(names):
            raise ValueError("parameter names must be unique")
        for name in names:
            if not _is_parameter_name(name):
                raise ValueError(
                    f"parameter name {name!r} is not a bounded lowercase token"
                )
        return self


class OperationPrecondition(ImmutableContract):
    """One typed, exact precondition over target or incident state."""

    precondition_id: Identifier
    field: PreconditionField
    operator: Literal["equals"] = "equals"
    expected: ParameterValue

    @model_validator(mode="after")
    def _validate_expected_type(self) -> OperationPrecondition:
        numeric_fields = {"target_version", "incident_version"}
        if self.field in numeric_fields and isinstance(self.expected, bool):
            raise ValueError(f"{self.field} requires an integer expected value")
        if self.field in numeric_fields and not isinstance(self.expected, int):
            raise ValueError(f"{self.field} requires an integer expected value")
        if self.field not in numeric_fields and not isinstance(self.expected, str):
            raise ValueError(f"{self.field} requires a string expected value")
        return self


class ExpectedPostcondition(ImmutableContract):
    """One typed, independently observable expected effect."""

    postcondition_id: Identifier
    field: PostconditionField
    operator: Literal["equals"] = "equals"
    expected: ParameterValue

    @model_validator(mode="after")
    def _validate_expected_type(self) -> ExpectedPostcondition:
        if self.field == "target_version" and not isinstance(self.expected, int):
            raise ValueError("target_version requires an integer expected value")
        if self.field == "current_marker" and not isinstance(self.expected, str):
            raise ValueError("current_marker requires a string expected value")
        return self


class OperationIntent(ImmutableContract):
    """The exact, immutable operation intent an approval binds.

    ``parameters_sha256`` is verified against the canonical parameters body, so
    the intent cannot carry a digest that disagrees with its own parameters.
    """

    operation_id: OperationId
    operation_version: StrictInt = Field(ge=1, le=INT_BOUND)
    execution_profile: ExecutionProfile = "simulation_only"
    parameters: OperationParameters
    parameters_sha256: Sha256Hex
    target: OperationTarget
    preconditions: tuple[OperationPrecondition, ...] = Field(
        min_length=1, max_length=MAX_PRECONDITIONS
    )
    expected_postconditions: tuple[ExpectedPostcondition, ...] = Field(
        min_length=1, max_length=MAX_POSTCONDITIONS
    )
    verifier_strategy_id: Identifier
    verifier_strategy_version: StrictInt = Field(ge=1, le=INT_BOUND)
    policy_version: PolicyVersion
    max_attempts: Literal[1] = 1
    material_incident_fields: tuple[MaterialIncidentField, ...] = Field(
        min_length=1, max_length=16
    )

    @model_validator(mode="after")
    def _validate_intent(self) -> OperationIntent:
        expected_parameters_hash = canonical_contract_sha256(
            self.parameters, record_type=_PARAMETERS_RECORD_TYPE
        )
        if self.parameters_sha256 != expected_parameters_hash:
            raise ValueError(
                "parameters_sha256 does not match the canonical parameters body"
            )
        precondition_ids = [item.precondition_id for item in self.preconditions]
        if len(set(precondition_ids)) != len(precondition_ids):
            raise ValueError("precondition IDs must be unique")
        postcondition_ids = [
            item.postcondition_id for item in self.expected_postconditions
        ]
        if len(set(postcondition_ids)) != len(postcondition_ids):
            raise ValueError("expected postcondition IDs must be unique")
        if len(set(self.material_incident_fields)) != len(
            self.material_incident_fields
        ):
            raise ValueError("material incident fields must be unique")
        return self


def compute_parameters_sha256(parameters: OperationParameters) -> str:
    """Canonical digest of a validated parameter set."""
    return canonical_contract_sha256(
        parameters, record_type=_PARAMETERS_RECORD_TYPE
    )


# ---------------------------------------------------------------------------
# Proposal
# ---------------------------------------------------------------------------


class OperationProposal(ImmutableContract):
    """A persisted typed proposal: exact intent plus frozen source reference.

    The proposal is not permission. It binds the source snapshot and the exact
    intent, and its hash must recompute from its canonical content.
    """

    proposal_id: Identifier
    incident_id: Identifier
    intent: OperationIntent
    source_snapshot: SourceSnapshotReference
    created_at: AwareTimestamp
    proposal_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_proposal(self) -> OperationProposal:
        if self.source_snapshot.incident_id != self.incident_id:
            raise ValueError(
                "proposal incident_id must match the source snapshot incident_id"
            )
        _assert_contract_hash(
            self, hash_field="proposal_sha256", record_type=_PROPOSAL_RECORD_TYPE
        )
        return self


def seal_operation_proposal(**payload: Any) -> OperationProposal:
    """Build a proposal and compute its canonical hash."""
    return _seal_contract(
        OperationProposal,
        payload,
        hash_field="proposal_sha256",
        record_type=_PROPOSAL_RECORD_TYPE,
    )


class ProposalLifecycleState(ImmutableContract):
    """Proposal lifecycle, deliberately separate from the immutable intent."""

    proposal_id: Identifier
    proposal_status: ProposalStatus
    version: StrictInt = Field(ge=1, le=INT_BOUND)
    updated_at: AwareTimestamp


# ---------------------------------------------------------------------------
# Authorization and approval
# ---------------------------------------------------------------------------


class AuthorizationDecision(ImmutableContract):
    """One reason-coded decision; approval-time and dispatch-time are separate."""

    decision_type: AuthorizationDecisionType
    allowed: StrictBool
    reason_code: AuthorizationReasonCode
    policy_version: PolicyVersion
    actor: ActorContext
    decided_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_reason(self) -> AuthorizationDecision:
        if self.allowed and self.reason_code != "APPROVED_POLICY_PERMITS":
            raise ValueError("an allowed decision must use APPROVED_POLICY_PERMITS")
        if not self.allowed and self.reason_code == "APPROVED_POLICY_PERMITS":
            raise ValueError("a denied decision must use a denial reason code")
        return self


class OperationApproval(ImmutableContract):
    """One trusted actor's authorization of one exact proposal.

    The approval reserves exactly one execution ID at creation and binds every
    operation-defining field, the source hashes, the verifier and policy
    versions, the approving identity, and its validity window.
    """

    approval_id: Identifier
    reserved_execution_id: Identifier
    proposal_id: Identifier
    proposal_sha256: Sha256Hex
    operation_id: OperationId
    operation_version: StrictInt = Field(ge=1, le=INT_BOUND)
    parameters_sha256: Sha256Hex
    target: OperationTarget
    verifier_strategy_id: Identifier
    verifier_strategy_version: StrictInt = Field(ge=1, le=INT_BOUND)
    policy_version: PolicyVersion
    execution_profile: ExecutionProfile = "simulation_only"
    approval_purpose: Literal["execute_simulated_operation"] = (
        "execute_simulated_operation"
    )
    max_attempts: Literal[1] = 1
    approver: ActorContext
    authorization: AuthorizationDecision
    approved_at: AwareTimestamp
    expires_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_approval(self) -> OperationApproval:
        if self.expires_at <= self.approved_at:
            raise ValueError("approval must expire after it is granted")
        if self.authorization.decision_type != "APPROVAL_AUTHORIZATION":
            raise ValueError("approval requires an APPROVAL_AUTHORIZATION decision")
        if not self.authorization.allowed:
            raise ValueError("approval requires an allowed authorization decision")
        if self.authorization.actor.actor_id != self.approver.actor_id:
            raise ValueError("authorization actor must match the approver")
        return self


class ApprovalConsumption(ImmutableContract):
    """Single-use consumption; the execution must use the reserved ID."""

    approval_id: Identifier
    reserved_execution_id: Identifier
    consumed_execution_id: Identifier
    consumed_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_reserved_binding(self) -> ApprovalConsumption:
        if self.consumed_execution_id != self.reserved_execution_id:
            raise ValueError(
                "consumed execution must equal the reserved execution ID"
            )
        return self


# ---------------------------------------------------------------------------
# Attempts and the attempt-marker boundary
# ---------------------------------------------------------------------------


class AttemptMarker(ImmutableContract):
    """The durable pre-dispatch marker: from here an effect may be possible."""

    attempt_id: Identifier
    execution_id: Identifier
    approval_id: Identifier
    attempt_sequence: Literal[1] = 1
    attempt_status: AttemptStatus = "MARKED"
    execution_idempotency_key_sha256: Sha256Hex
    marker_committed_at: AwareTimestamp


class DispatchResult(ImmutableContract):
    """Bounded adapter-reported dispatch detail; never effect evidence."""

    dispatch_status: Literal["RETURNED", "ERROR", "TIMEOUT"]
    error_code: ExecutionErrorCode | None = None
    provider_reference: BoundedText | None = None
    observed_at: AwareTimestamp
    is_effect_evidence: Literal[False] = False

    @model_validator(mode="after")
    def _validate_dispatch_result(self) -> DispatchResult:
        if self.dispatch_status == "RETURNED":
            if self.error_code is not None:
                raise ValueError("a returned dispatch cannot carry an error code")
        elif self.error_code is None:
            raise ValueError("an error or timeout dispatch requires an error code")
        return self


class ExecutionAttempt(ImmutableContract):
    """Attempt metadata around the marker; it never claims verified success."""

    attempt_id: Identifier
    execution_id: Identifier
    attempt_sequence: Literal[1] = 1
    attempt_status: AttemptStatus = "MARKED"
    execution_idempotency_key_sha256: Sha256Hex
    marker_committed_at: AwareTimestamp
    dispatch_intent_recorded_at: AwareTimestamp | None = None
    dispatch_result: DispatchResult | None = None

    @model_validator(mode="after")
    def _validate_attempt_timeline(self) -> ExecutionAttempt:
        if self.dispatch_intent_recorded_at is not None:
            if self.dispatch_intent_recorded_at < self.marker_committed_at:
                raise ValueError(
                    "dispatch intent cannot predate the committed attempt marker"
                )
        if self.dispatch_result is not None:
            if self.dispatch_intent_recorded_at is None:
                raise ValueError(
                    "a dispatch result requires a recorded dispatch intent"
                )
            if self.dispatch_result.observed_at < self.dispatch_intent_recorded_at:
                raise ValueError(
                    "dispatch result cannot predate the recorded dispatch intent"
                )
        return self


# ---------------------------------------------------------------------------
# Independent verification
# ---------------------------------------------------------------------------


class ObservedTargetState(ImmutableContract):
    """Independent target observation bound to target identity and version."""

    target_id: Identifier
    environment: Environment
    target_version: StrictInt = Field(ge=0, le=INT_BOUND)
    current_marker: MarkerValue | None = None
    observed_at: AwareTimestamp


class PostconditionResult(ImmutableContract):
    """Evaluation of one expected postcondition against observed state."""

    postcondition_id: Identifier
    satisfied: StrictBool
    observed_value: ParameterValue | None = None


class VerificationReference(ImmutableContract):
    """The reference a SUCCEEDED, FAILED, or PARTIAL outcome must retain."""

    verification_id: Identifier
    verification_sha256: Sha256Hex
    execution_id: Identifier
    attempt_id: Identifier
    classification: VerificationClassification
    verifier_strategy_id: Identifier
    verifier_strategy_version: StrictInt = Field(ge=1, le=INT_BOUND)
    observed_at: AwareTimestamp


class ExecutionVerification(ImmutableContract):
    """Independent observations and the classification they support.

    The adapter result is not an input. Every required postcondition identity is
    declared, checked, and either passed or failed, so SUCCEEDED cannot be
    claimed from a partial observation set.
    """

    verification_id: Identifier
    execution_id: Identifier
    attempt_id: Identifier
    operation_id: OperationId
    operation_version: StrictInt = Field(ge=1, le=INT_BOUND)
    target: OperationTarget
    verifier_strategy_id: Identifier
    verifier_strategy_version: StrictInt = Field(ge=1, le=INT_BOUND)
    observed_at: AwareTimestamp
    before_observation: ObservedTargetState | None = None
    after_observation: ObservedTargetState
    required_postcondition_ids: tuple[Identifier, ...] = Field(
        min_length=1, max_length=MAX_POSTCONDITIONS
    )
    checked_postcondition_ids: tuple[Identifier, ...] = Field(
        min_length=1, max_length=MAX_POSTCONDITIONS
    )
    passed_postcondition_ids: tuple[Identifier, ...] = Field(
        default_factory=tuple, max_length=MAX_POSTCONDITIONS
    )
    failed_postcondition_ids: tuple[Identifier, ...] = Field(
        default_factory=tuple, max_length=MAX_POSTCONDITIONS
    )
    postcondition_results: tuple[PostconditionResult, ...] = Field(
        min_length=1, max_length=MAX_POSTCONDITIONS
    )
    inconclusive_reasons: tuple[BoundedText, ...] = Field(
        default_factory=tuple, max_length=MAX_INCONCLUSIVE_REASONS
    )
    classification: VerificationClassification
    verification_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_verification(self) -> ExecutionVerification:
        required = set(self.required_postcondition_ids)
        checked = set(self.checked_postcondition_ids)
        passed = set(self.passed_postcondition_ids)
        failed = set(self.failed_postcondition_ids)

        if len(required) != len(self.required_postcondition_ids):
            raise ValueError("required postcondition IDs must be unique")
        if len(checked) != len(self.checked_postcondition_ids):
            raise ValueError("checked postcondition IDs must be unique")
        if not checked <= required:
            raise ValueError("checked postconditions must be required postconditions")
        if not passed <= checked or not failed <= checked:
            raise ValueError("passed/failed postconditions must have been checked")
        if passed & failed:
            raise ValueError("a postcondition cannot both pass and fail")

        result_ids = [item.postcondition_id for item in self.postcondition_results]
        if len(set(result_ids)) != len(result_ids):
            raise ValueError("postcondition results must be unique")
        if set(result_ids) != checked:
            raise ValueError(
                "postcondition results must cover exactly the checked postconditions"
            )
        for item in self.postcondition_results:
            expected_membership = item.satisfied
            if expected_membership != (item.postcondition_id in passed):
                raise ValueError(
                    "postcondition result disagrees with the passed/failed sets"
                )

        if self.classification == "SUCCEEDED":
            if failed or passed != required:
                raise ValueError(
                    "SUCCEEDED requires every required postcondition to pass"
                )
        elif self.classification == "FAILED":
            if passed or failed != required:
                raise ValueError(
                    "FAILED requires every required postcondition to fail"
                )
        elif self.classification == "PARTIAL":
            if checked != required:
                raise ValueError(
                    "PARTIAL requires every required postcondition to be checked"
                )
            if not passed or not failed:
                raise ValueError(
                    "PARTIAL requires at least one pass and at least one miss"
                )
            if passed | failed != required:
                raise ValueError(
                    "PARTIAL requires every required postcondition to pass or fail"
                )
        else:
            if not self.inconclusive_reasons:
                raise ValueError(
                    "UNKNOWN verification requires at least one inconclusive reason"
                )

        after = self.after_observation
        if (
            after.target_id != self.target.target_id
            or after.environment != self.target.environment
        ):
            raise ValueError(
                "verification observation must match the approved target identity"
            )
        if self.before_observation is not None:
            before = self.before_observation
            if (
                before.target_id != self.target.target_id
                or before.environment != self.target.environment
            ):
                raise ValueError(
                    "before observation must match the approved target identity"
                )

        _assert_contract_hash(
            self,
            hash_field="verification_sha256",
            record_type=_VERIFICATION_RECORD_TYPE,
        )
        return self


def seal_execution_verification(**payload: Any) -> ExecutionVerification:
    """Build a verification record and compute its canonical digest."""
    return _seal_contract(
        ExecutionVerification,
        payload,
        hash_field="verification_sha256",
        record_type=_VERIFICATION_RECORD_TYPE,
    )


def verification_reference_from(
    verification: ExecutionVerification,
) -> VerificationReference:
    """Derive the immutable reference a terminal outcome must retain."""
    return VerificationReference(
        verification_id=verification.verification_id,
        verification_sha256=verification.verification_sha256,
        execution_id=verification.execution_id,
        attempt_id=verification.attempt_id,
        classification=verification.classification,
        verifier_strategy_id=verification.verifier_strategy_id,
        verifier_strategy_version=verification.verifier_strategy_version,
        observed_at=verification.observed_at,
    )


def verification_reference_conflicts(
    *,
    verification: ExecutionVerification,
    reference: VerificationReference,
) -> tuple[str, ...]:
    """Which reference fields disagree with the full verification record.

    An outcome record retains only the reference, so a coordinator must also
    keep the verification record; this helper proves the reference is not a
    free-standing success claim.
    """
    expected = verification_reference_from(verification)
    conflicts: list[str] = []
    for field_name in VerificationReference.model_fields:
        if getattr(reference, field_name) != getattr(expected, field_name):
            conflicts.append(field_name)
    return tuple(conflicts)


# ---------------------------------------------------------------------------
# Execution lifecycle and immutable terminal outcome
# ---------------------------------------------------------------------------


def _validate_outcome_evidence(
    *,
    outcome: str,
    execution_id: str,
    attempt_id: str | None,
    reference: VerificationReference | None,
) -> None:
    """Cross-record evidence rules for an execution outcome."""
    if outcome in {"SUCCEEDED", "FAILED", "PARTIAL"}:
        if attempt_id is None:
            raise ValueError(f"{outcome} requires a committed attempt marker")
        if reference is None:
            raise ValueError(f"{outcome} requires a verification reference")
        if reference.classification != outcome:
            raise ValueError(
                "verification classification must equal the execution outcome"
            )
        if reference.execution_id != execution_id:
            raise ValueError("verification reference belongs to another execution")
        if reference.attempt_id != attempt_id:
            raise ValueError("verification reference belongs to another attempt")
    elif outcome in {"BLOCKED", "CANCELLED"}:
        if attempt_id is not None or reference is not None:
            raise ValueError(
                f"{outcome} is only possible before an attempt marker exists"
            )
    elif outcome == "UNKNOWN":
        if attempt_id is None:
            raise ValueError(
                "UNKNOWN requires a committed attempt marker: an un-attempted "
                "execution is BLOCKED, not uncertain"
            )
    else:  # pragma: no cover - Literal validation already rejects this
        raise ValueError(f"unsupported execution outcome {outcome!r}")


class ExecutionRecord(ImmutableContract):
    """Execution lifecycle plus its single immutable terminal outcome."""

    execution_id: Identifier
    approval_id: Identifier
    proposal_id: Identifier
    proposal_sha256: Sha256Hex
    incident_id: Identifier
    execution_profile: ExecutionProfile = "simulation_only"
    phase: ExecutionPhase
    outcome: ExecutionOutcome | None = None
    execution_version: StrictInt = Field(ge=1, le=INT_BOUND)
    attempt_id: Identifier | None = None
    verification_reference: VerificationReference | None = None
    created_at: AwareTimestamp
    updated_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_phase(self) -> ExecutionRecord:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot predate created_at")
        if self.phase == "TERMINAL":
            if self.outcome is None:
                raise ValueError("TERMINAL requires a terminal outcome")
            _validate_outcome_evidence(
                outcome=self.outcome,
                execution_id=self.execution_id,
                attempt_id=self.attempt_id,
                reference=self.verification_reference,
            )
            return self
        if self.outcome is not None:
            raise ValueError("execution_outcome must be null before TERMINAL")
        if self.verification_reference is not None:
            raise ValueError(
                "verification_reference is recorded only with a terminal outcome"
            )
        if self.phase == "PREFLIGHT":
            if self.attempt_id is not None:
                raise ValueError("PREFLIGHT cannot reference an attempt marker")
        elif self.attempt_id is None:
            raise ValueError(
                f"{self.phase} requires a committed attempt marker"
            )
        return self


class ExecutionOutcomeRecord(ImmutableContract):
    """The immutable terminal classification; reconciliation never rewrites it."""

    execution_id: Identifier
    approval_id: Identifier
    attempt_id: Identifier | None = None
    outcome: ExecutionOutcome
    verification_reference: VerificationReference | None = None
    final_execution_version: StrictInt = Field(ge=1, le=INT_BOUND)
    classified_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_outcome(self) -> ExecutionOutcomeRecord:
        _validate_outcome_evidence(
            outcome=self.outcome,
            execution_id=self.execution_id,
            attempt_id=self.attempt_id,
            reference=self.verification_reference,
        )
        return self


# ---------------------------------------------------------------------------
# Reconciliation: separate lifecycle, separate resolution
# ---------------------------------------------------------------------------


class ReconciliationObservation(ImmutableContract):
    """One bounded read-only observation made during reconciliation."""

    observation_id: Identifier
    target_state: ObservedTargetState


class ExecutionReconciliation(ImmutableContract):
    """Reconciliation lifecycle for an execution whose outcome was UNKNOWN.

    There is no dispatch, adapter, attempt, or execution-outcome field here: a
    reconciliation can observe and record, never re-run the operation.
    """

    reconciliation_id: Identifier
    execution_id: Identifier
    original_outcome: Literal["UNKNOWN"]
    reconciliation_phase: ReconciliationPhase
    observations: tuple[ReconciliationObservation, ...] = Field(
        default_factory=tuple, max_length=MAX_RECONCILIATION_OBSERVATIONS
    )
    created_at: AwareTimestamp
    updated_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_reconciliation(self) -> ExecutionReconciliation:
        if self.updated_at < self.created_at:
            raise ValueError("updated_at cannot predate created_at")
        if self.reconciliation_phase == "PENDING" and self.observations:
            raise ValueError("PENDING reconciliation cannot carry observations")
        return self


class ReconciliationResolutionRecord(ImmutableContract):
    """A completed reconciliation's resolution, separate from its lifecycle."""

    reconciliation_id: Identifier
    execution_id: Identifier
    reconciliation_phase: Literal["COMPLETED"] = "COMPLETED"
    resolution: ReconciliationResolution
    resolved_at: AwareTimestamp


# ---------------------------------------------------------------------------
# Audit events and bounded domain errors
# ---------------------------------------------------------------------------


class AuditEvent(ImmutableContract):
    """Validated, bounded audit content with an integrity checksum.

    ``event_sha256`` detects mismatched content; it is not a signature and is
    not tamper evidence against an actor who can rewrite the database. The
    event is append-only by application and storage discipline.
    """

    event_id: Identifier
    event_type: AuditEventType
    occurred_at: AwareTimestamp
    actor: ActorContext | None = None
    incident_id: Identifier | None = None
    proposal_id: Identifier | None = None
    approval_id: Identifier | None = None
    execution_id: Identifier | None = None
    attempt_id: Identifier | None = None
    lease_id: Identifier | None = None
    operation_id: OperationId | None = None
    policy_version: PolicyVersion | None = None
    state_before: StateToken | None = None
    state_after: StateToken | None = None
    reason_code: ExecutionErrorCode | None = None
    details: dict[str, AuditDetailValue] = Field(
        default_factory=dict, max_length=MAX_AUDIT_DETAILS
    )
    event_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_audit_event(self) -> AuditEvent:
        for key in self.details:
            if not _is_parameter_name(key):
                raise ValueError(
                    f"audit detail key {key!r} is not a bounded lowercase token"
                )
            folded = key.casefold()
            if any(token in folded for token in _SENSITIVE_DETAIL_KEY_TOKENS):
                raise ValueError(
                    f"audit detail key {key!r} may name a secret or credential"
                )
        _assert_contract_hash(
            self, hash_field="event_sha256", record_type=_AUDIT_RECORD_TYPE
        )
        return self


def seal_audit_event(**payload: Any) -> AuditEvent:
    """Build an audit event and compute its integrity checksum."""
    return _seal_contract(
        AuditEvent,
        payload,
        hash_field="event_sha256",
        record_type=_AUDIT_RECORD_TYPE,
    )


class ExecutionError(ImmutableContract):
    """Bounded, stable error classification with no free-form exception text."""

    code: ExecutionErrorCode
    retryable: StrictBool = False
    occurred_at: AwareTimestamp | None = None


# ---------------------------------------------------------------------------
# Idempotency: request layer and execution layer
# ---------------------------------------------------------------------------


class RequestIdempotencyScope(ImmutableContract):
    """Scope that prevents a key from being reused across actors or operations."""

    actor_id: Identifier
    request_operation: Identifier
    resource_scope: Identifier


class RequestIdempotencyRecord(ImmutableContract):
    """Request idempotency without the raw key.

    Records are retained for the lifetime of the linked resource; Phase 0.28
    performs no garbage collection. A future compaction must use a tombstone
    (``status="TOMBSTONE"``) that keeps the key fingerprint and payload hash so
    an old key can never be silently reused.
    """

    idempotency_key_sha256: Sha256Hex
    scope: RequestIdempotencyScope
    request_payload_sha256: Sha256Hex
    linked_resource_type: OperationScope
    linked_resource_id: Identifier
    response_reference: BoundedText
    created_at: AwareTimestamp
    status: Literal["ACTIVE", "TOMBSTONE"] = "ACTIVE"
    tombstoned_at: AwareTimestamp | None = None

    @model_validator(mode="after")
    def _validate_tombstone(self) -> RequestIdempotencyRecord:
        if self.status == "TOMBSTONE" and self.tombstoned_at is None:
            raise ValueError("a tombstone requires tombstoned_at")
        if self.status == "ACTIVE" and self.tombstoned_at is not None:
            raise ValueError("an active idempotency record cannot be tombstoned")
        if (
            self.tombstoned_at is not None
            and self.tombstoned_at < self.created_at
        ):
            raise ValueError("tombstoned_at cannot predate record creation")
        return self


def request_idempotency_key_sha256(
    *, raw_key: str, scope: RequestIdempotencyScope
) -> str:
    """Hash a request key under actor/operation/resource scope."""
    if not isinstance(raw_key, str) or not raw_key:
        raise ValueError("idempotency key must be a non-empty string")
    if len(raw_key) > MAX_IDEMPOTENCY_KEY_LENGTH:
        raise ValueError(
            f"idempotency key must be at most {MAX_IDEMPOTENCY_KEY_LENGTH} "
            "characters"
        )
    return canonical_sha256(
        {
            "key": raw_key,
            "scope": scope.model_dump(mode="python"),
        },
        record_type=_REQUEST_IDEMPOTENCY_RECORD_TYPE,
        contract_version=EXECUTION_CONTRACT_VERSION,
    )


def execution_idempotency_key_sha256(
    *,
    execution_id: str,
    approval_id: str,
    operation_id: str,
    operation_version: int,
    target: OperationTarget,
    canonical_parameters_sha256: str,
) -> str:
    """Stable execution-intent key: no attempt, lease, worker, or retry fields."""
    return canonical_sha256(
        {
            "execution_id": execution_id,
            "approval_id": approval_id,
            "operation_id": operation_id,
            "operation_version": operation_version,
            "target_identity": {
                "target_type": target.target_type,
                "target_id": target.target_id,
                "environment": target.environment,
            },
            "canonical_parameters_sha256": canonical_parameters_sha256,
        },
        record_type=_EXECUTION_IDEMPOTENCY_RECORD_TYPE,
        contract_version=EXECUTION_CONTRACT_VERSION,
    )


class ExecutionIdempotencyKey(ImmutableContract):
    """Execution/provider idempotency derived from immutable intent only."""

    execution_id: Identifier
    approval_id: Identifier
    operation_id: OperationId
    operation_version: StrictInt = Field(ge=1, le=INT_BOUND)
    target: OperationTarget
    canonical_parameters_sha256: Sha256Hex
    key_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_key(self) -> ExecutionIdempotencyKey:
        expected = execution_idempotency_key_sha256(
            execution_id=self.execution_id,
            approval_id=self.approval_id,
            operation_id=self.operation_id,
            operation_version=self.operation_version,
            target=self.target,
            canonical_parameters_sha256=self.canonical_parameters_sha256,
        )
        if self.key_sha256 != expected:
            raise ValueError(
                "key_sha256 does not match the immutable execution intent"
            )
        return self


def build_execution_idempotency_key(**payload: Any) -> ExecutionIdempotencyKey:
    """Derive the stable execution idempotency key from immutable intent."""
    key = execution_idempotency_key_sha256(
        execution_id=payload["execution_id"],
        approval_id=payload["approval_id"],
        operation_id=payload["operation_id"],
        operation_version=payload["operation_version"],
        target=payload["target"],
        canonical_parameters_sha256=payload["canonical_parameters_sha256"],
    )
    return ExecutionIdempotencyKey(**payload, key_sha256=key)


__all__ = [
    "ActorContext",
    "ActorType",
    "ApprovalConsumption",
    "AttemptMarker",
    "AttemptStatus",
    "AuditDetailValue",
    "AuditEvent",
    "AuditEventType",
    "AuthorizationDecision",
    "AuthorizationDecisionType",
    "AuthorizationReasonCode",
    "BoundedText",
    "CapabilityName",
    "DispatchResult",
    "Environment",
    "ExecutionAttempt",
    "ExecutionError",
    "ExecutionErrorCode",
    "ExecutionIdempotencyKey",
    "ExecutionOutcome",
    "ExecutionOutcomeRecord",
    "ExecutionPhase",
    "ExecutionProfile",
    "ExecutionReconciliation",
    "ExecutionRecord",
    "ExecutionVerification",
    "ExpectedPostcondition",
    "Identifier",
    "ImmutableContract",
    "MarkerValue",
    "MaterialIncidentField",
    "ObservedTargetState",
    "OperationApproval",
    "OperationId",
    "OperationIntent",
    "OperationParameters",
    "OperationPrecondition",
    "OperationProposal",
    "OperationScope",
    "OperationTarget",
    "PHASE_028_MINIMUM_MATERIAL_FIELDS",
    "ParameterValue",
    "PolicyVersion",
    "PostconditionResult",
    "PreconditionField",
    "PostconditionField",
    "ProposalLifecycleState",
    "ProposalStatus",
    "ReconciliationObservation",
    "ReconciliationPhase",
    "ReconciliationResolution",
    "ReconciliationResolutionRecord",
    "RequestIdempotencyRecord",
    "RequestIdempotencyScope",
    "Sha256Hex",
    "SourceHashClaim",
    "SourceSnapshotDigests",
    "SourceSnapshotReference",
    "StateToken",
    "VerificationClassification",
    "VerificationReference",
    "VersionedContract",
    "build_execution_idempotency_key",
    "compute_parameters_sha256",
    "execution_idempotency_key_sha256",
    "hash_claim_conflicts",
    "request_idempotency_key_sha256",
    "seal_audit_event",
    "seal_execution_verification",
    "seal_operation_proposal",
    "verification_reference_conflicts",
    "verification_reference_from",
]
