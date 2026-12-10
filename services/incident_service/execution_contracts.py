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
* actor identity is *claimed* by :class:`ActorContext`. The model is data, not
  proof: a future coordinator must resolve it through a trusted server-side
  identity provider and must never treat client JSON as authenticated;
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
#: Tri-state per-postcondition outcome. ``INCONCLUSIVE`` is a distinct state:
#: an unreadable observation is never recorded as a known false comparison.
PostconditionStatus = Literal["SATISFIED", "NOT_SATISFIED", "INCONCLUSIVE"]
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
#: Bounded lowercase ASCII audit detail key; validated, never silently rewritten.
AuditDetailKey = Annotated[
    str,
    StringConstraints(
        strict=True, min_length=1, max_length=MAX_PARAMETER_NAME_LENGTH
    ),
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
    """A trusted actor *record*, supplied by a server-side identity provider.

    This model is data, not proof. ``authenticated=True`` and
    ``identity_source="trusted_identity_provider"`` are validated contract
    fields, not evidence that a trusted provider created the object. Pydantic
    validation and ``frozen=True`` do not authenticate a caller and cannot turn
    client-controlled JSON into trusted identity.

    A future coordinator may accept an ``ActorContext`` only from a trusted,
    server-side ``IdentityProvider`` implementation, constructed after its own
    authentication and authorization checks. Untrusted request JSON must never
    be deserialized directly into a privileged ``ActorContext`` and trusted.
    Phase 0.28.1 defines this contract only and contains no ``IdentityProvider``
    implementation. A test-only provider may construct
    ``actor_type="test_identity"`` in an isolated harness.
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
    ``execution_profile`` is fixed to ``"simulation_only"`` and is an enforced
    invariant, not a convention: the intent target must be ``"simulation"``.
    The broad :data:`Environment` type stays available for read-only
    observation and reference contracts.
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
        # Enforced Phase 0.28 invariant: a simulation-only profile can never
        # describe a staging or production target.
        if self.target.environment != "simulation":
            raise ValueError(
                "a simulation_only operation intent must target "
                f"environment='simulation', not {self.target.environment!r}"
            )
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
    versions, the approving identity, and its validity window. Its model
    validator enforces the complete authorization binding: exact policy
    version, full actor-context equality, timestamp ordering, and a simulation
    target. An approval therefore cannot represent authorization for a real
    environment even before any cross-record helper runs.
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
        # Exact policy version: a decision taken under another policy version
        # never authorizes this approval.
        if self.authorization.policy_version != self.policy_version:
            raise ValueError(
                "approval requires authorization.policy_version == "
                f"approval.policy_version ({self.authorization.policy_version!r} "
                f"!= {self.policy_version!r})"
            )
        # Complete actor-context equality, not just actor_id: identity provider,
        # actor type, roles, authentication timestamp, and expiry must all agree.
        if self.authorization.actor != self.approver:
            raise ValueError(
                "approval requires the authorization actor context to equal the "
                "approver context across every identity-bearing field"
            )
        # Timestamp ordering: authenticate -> decide -> approve.
        if self.authorization.decided_at < self.authorization.actor.authenticated_at:
            raise ValueError(
                "the actor must have authenticated no later than the "
                "authorization decision"
            )
        if self.authorization.decided_at > self.approved_at:
            raise ValueError(
                "the authorization decision must not be later than approved_at"
            )
        # An actor context that has expired cannot approve or stay approval-valid.
        actor_expiry = self.approver.expires_at
        if actor_expiry is not None:
            if self.authorization.decided_at >= actor_expiry:
                raise ValueError(
                    "the authorization decision must predate actor expiry"
                )
            if self.approved_at >= actor_expiry:
                raise ValueError("the approval must predate actor expiry")
            if self.expires_at > actor_expiry:
                raise ValueError(
                    "the approval must not outlive the approver's actor context"
                )
        # Enforced Phase 0.28 invariant: an approval can never authorize a real
        # environment, independently of any later proposal-binding helper.
        if self.target.environment != "simulation":
            raise ValueError(
                "a simulation_only approval must bind a simulation target, "
                f"not {self.target.environment!r}"
            )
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
    """Independent target observation bound to target identity and version.

    ``target_version_readable`` and ``current_marker_readable`` distinguish a
    value that is genuinely absent from one the reader could not obtain. An
    unreadable field is ``None`` with its ``*_readable`` flag ``False`` and can
    only support an ``INCONCLUSIVE`` postcondition result, never a false
    negative. A readable ``current_marker`` of ``None`` is a *known absent*
    marker, which is a real observed state.
    """

    target_id: Identifier
    environment: Environment
    target_version: StrictInt | None = Field(default=None, ge=0, le=INT_BOUND)
    target_version_readable: StrictBool = True
    current_marker: MarkerValue | None = None
    current_marker_readable: StrictBool = True
    observed_at: AwareTimestamp

    @model_validator(mode="after")
    def _validate_readability(self) -> ObservedTargetState:
        if not self.target_version_readable and self.target_version is not None:
            raise ValueError(
                "an unreadable target_version cannot carry an observed value"
            )
        if self.target_version_readable and self.target_version is None:
            raise ValueError(
                "a readable target_version must carry an observed value"
            )
        if not self.current_marker_readable and self.current_marker is not None:
            raise ValueError(
                "an unreadable current_marker cannot carry an observed value"
            )
        return self


class PostconditionResult(ImmutableContract):
    """Tri-state evaluation of one expected postcondition.

    ``status`` is the single source of truth: an unreadable observation is
    ``INCONCLUSIVE`` and is never recorded as ``NOT_SATISFIED``.
    ``observed_value`` carries the value actually compared, and is ``None`` when
    nothing could be read or when the marker was genuinely absent.
    """

    postcondition_id: Identifier
    status: PostconditionStatus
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
    declared and checked, and each result carries an explicit tri-state status,
    so SUCCEEDED cannot be claimed from a partial observation set and an
    unreadable value cannot be reported as a known failure. This validator
    checks internal consistency only; binding the record to the exact approved
    intent is the separate :func:`validate_verification_binds_intent` API.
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
        if len(passed) != len(self.passed_postcondition_ids):
            raise ValueError("passed postcondition IDs must be unique")
        if len(failed) != len(self.failed_postcondition_ids):
            raise ValueError("failed postcondition IDs must be unique")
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

        derived_passed = {
            item.postcondition_id
            for item in self.postcondition_results
            if item.status == "SATISFIED"
        }
        derived_failed = {
            item.postcondition_id
            for item in self.postcondition_results
            if item.status == "NOT_SATISFIED"
        }
        derived_inconclusive = {
            item.postcondition_id
            for item in self.postcondition_results
            if item.status == "INCONCLUSIVE"
        }
        if derived_passed != passed or derived_failed != failed:
            raise ValueError(
                "postcondition results disagree with the passed/failed sets"
            )
        # A required postcondition that was never checked is also unobserved, so
        # it must be treated as inconclusive rather than silently dropped.
        inconclusive = derived_inconclusive | (required - checked)
        conclusively_checked = checked - derived_inconclusive

        if self.classification == "SUCCEEDED":
            if inconclusive or failed or conclusively_checked != required:
                raise ValueError(
                    "SUCCEEDED requires every required postcondition to be "
                    "observed and satisfied"
                )
        elif self.classification == "FAILED":
            if inconclusive or passed or conclusively_checked != required:
                raise ValueError(
                    "FAILED requires every required postcondition to be "
                    "observed and not satisfied"
                )
        elif self.classification == "PARTIAL":
            if inconclusive or conclusively_checked != required:
                raise ValueError(
                    "PARTIAL requires every required postcondition to be "
                    "observed conclusively"
                )
            if not passed or not failed:
                raise ValueError(
                    "PARTIAL requires at least one satisfied and at least one "
                    "not-satisfied postcondition"
                )
        else:
            if not inconclusive:
                raise ValueError(
                    "UNKNOWN verification requires at least one genuinely "
                    "inconclusive required postcondition"
                )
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
# Cross-record validation: bind ExecutionVerification to exact OperationIntent
# ---------------------------------------------------------------------------


def _observed_postcondition_value(
    observation: ObservedTargetState, field: PostconditionField
) -> tuple[object, bool]:
    """Extract the actual observed value and its readability for one field."""
    if field == "target_version":
        return observation.target_version, observation.target_version_readable
    return observation.current_marker, observation.current_marker_readable


def validate_verification_binds_intent(
    *,
    verification: ExecutionVerification,
    intent: OperationIntent,
    execution_id: str,
    attempt_id: str,
    reference: VerificationReference | None = None,
) -> None:
    """Prove a verification describes exactly the approved intent and observation.

    A model validator on :class:`ExecutionVerification` cannot see a separate
    :class:`OperationIntent`, so this is an explicit cross-record API rather
    than a hidden dependency. A future coordinator must call it with the exact
    approved intent and the committed attempt identifiers *before* deriving a
    terminal :class:`VerificationReference` from the record. It is pure: no
    store, clock, provider, adapter, or module-global state is consulted.

    The function rejects every way the verification can drift from the approval:
    the execution/attempt it names, the operation and its version, the approved
    target identity and environment, the verifier strategy, the required
    postcondition set, the mapping from postcondition IDs to approved fields and
    expected values, the actual observed values, the per-postcondition tri-state
    status, and the resulting classification. ``after_observation`` is the only
    source of actual values, so a correctly recomputed hash over a false claim is
    still rejected.

    Exact matching semantics for version-bearing fields:

    - verification.target.target_version must exactly equal
      intent.target.target_version.
    - If before_observation is present and its target_version_readable flag is True,
      then before_observation.target_version must equal intent.target.target_version.
    - If before_observation.target_version_readable is False, the unreadable value
      carries no value and is not compared as if known (no mismatch is invented).
    - If before_observation is absent (None), the optional contract is preserved;
      absence is not evidence of a precondition match.
    - after_observation.target_version may legitimately differ from the approved
      pre-dispatch version when the approved target-version postcondition expects that
      change; it is checked against the approved postcondition, not by comparing it
      directly to the pre-dispatch version.

    Raises ``ValueError`` on any mismatch. The verification's own canonical hash
    is re-asserted here so callers cannot reach this path with a mutated body.
    """

    if verification.execution_id != execution_id:
        raise ValueError(
            "verification belongs to another execution than the committed attempt"
        )
    if verification.attempt_id != attempt_id:
        raise ValueError(
            "verification belongs to another attempt than the committed attempt"
        )
    if verification.operation_id != intent.operation_id:
        raise ValueError("verification operation_id does not match the intent")
    if verification.operation_version != intent.operation_version:
        raise ValueError("verification operation_version does not match the intent")
    if verification.target.target_type != intent.target.target_type:
        raise ValueError("verification target_type does not match the intent")
    if verification.target.target_id != intent.target.target_id:
        raise ValueError("verification target_id does not match the intent")
    if verification.target.environment != intent.target.environment:
        raise ValueError("verification environment does not match the intent")
    if verification.target.target_version != intent.target.target_version:
        raise ValueError(
            f"verification target_version {verification.target.target_version!r} "
            f"does not match the approved intent target_version {intent.target.target_version!r}"
        )
    # when a before_observation is supplied and its target version is readable,
    # it must not contradict the approved pre-dispatch target version
    if verification.before_observation is not None:
        before = verification.before_observation
        if before.target_version_readable and before.target_version is not None:
            if before.target_version != intent.target.target_version:
                raise ValueError(
                    f"before_observation target_version {before.target_version!r} "
                    f"does not match the approved intent target_version {intent.target.target_version!r}"
                )
    if verification.verifier_strategy_id != intent.verifier_strategy_id:
        raise ValueError("verification verifier strategy ID does not match the intent")
    if verification.verifier_strategy_version != intent.verifier_strategy_version:
        raise ValueError(
            "verification verifier strategy version does not match the intent"
        )

    approved: dict[str, ExpectedPostcondition] = {}
    approved_fields: dict[str, str] = {}
    for postcondition in intent.expected_postconditions:
        if postcondition.postcondition_id in approved:
            raise ValueError(
                "the approved intent has ambiguous postcondition IDs"
            )
        if postcondition.field in approved_fields:
            raise ValueError(
                "the approved intent declares an ambiguous duplicate postcondition "
                f"field {postcondition.field!r}"
            )
        approved[postcondition.postcondition_id] = postcondition
        approved_fields[postcondition.field] = postcondition.postcondition_id

    required = set(verification.required_postcondition_ids)
    if len(required) != len(verification.required_postcondition_ids):
        raise ValueError("required postcondition IDs must be unique")
    if required != set(approved):
        missing = set(approved) - required
        extra = required - set(approved)
        raise ValueError(
            "verification required postconditions must equal the approved set; "
            f"missing={sorted(missing)}, extra={sorted(extra)}"
        )

    checked = set(verification.checked_postcondition_ids)
    if not checked <= required:
        raise ValueError("checked postconditions must be approved postconditions")
    result_ids = [item.postcondition_id for item in verification.postcondition_results]
    if len(set(result_ids)) != len(result_ids):
        raise ValueError("postcondition results must be unique")
    if set(result_ids) != checked:
        raise ValueError(
            "postcondition results must cover exactly the checked postconditions"
        )

    derived_passed: set[str] = set()
    derived_failed: set[str] = set()
    derived_inconclusive: set[str] = set()
    for result in verification.postcondition_results:
        postcondition = approved[result.postcondition_id]
        actual, readable = _observed_postcondition_value(
            verification.after_observation, postcondition.field
        )
        if not readable:
            if result.status != "INCONCLUSIVE":
                raise ValueError(
                    "an unreadable postcondition must be recorded as INCONCLUSIVE, "
                    f"not {result.status!r}"
                )
            if result.observed_value is not None:
                raise ValueError(
                    "an inconclusive postcondition cannot claim an observed value"
                )
            derived_inconclusive.add(result.postcondition_id)
            continue
        expected_status = (
            "SATISFIED" if actual == postcondition.expected else "NOT_SATISFIED"
        )
        if result.status != expected_status:
            raise ValueError(
                f"postcondition {result.postcondition_id!r} status {result.status!r} "
                f"contradicts the approved equals comparison ({expected_status!r})"
            )
        if result.observed_value != actual:
            raise ValueError(
                f"postcondition {result.postcondition_id!r} observed_value contradicts "
                "after_observation"
            )
        if expected_status == "SATISFIED":
            derived_passed.add(result.postcondition_id)
        else:
            derived_failed.add(result.postcondition_id)

    unobserved = required - checked
    inconclusive = derived_inconclusive | unobserved

    declared_passed = set(verification.passed_postcondition_ids)
    declared_failed = set(verification.failed_postcondition_ids)
    if declared_passed != derived_passed:
        raise ValueError(
            "passed postcondition IDs disagree with the observed results"
        )
    if declared_failed != derived_failed:
        raise ValueError(
            "failed postcondition IDs disagree with the observed results"
        )

    if inconclusive:
        expected_classification = "UNKNOWN"
    elif not derived_failed:
        expected_classification = "SUCCEEDED"
    elif not derived_passed:
        expected_classification = "FAILED"
    else:
        expected_classification = "PARTIAL"
    if verification.classification != expected_classification:
        raise ValueError(
            f"verification classification {verification.classification!r} does not "
            f"match the observed results ({expected_classification!r})"
        )
    if expected_classification == "UNKNOWN" and not verification.inconclusive_reasons:
        raise ValueError("an UNKNOWN verification requires an inconclusive reason")

    _assert_contract_hash(
        verification,
        hash_field="verification_sha256",
        record_type=_VERIFICATION_RECORD_TYPE,
    )

    if reference is not None:
        conflicts = verification_reference_conflicts(
            verification=verification, reference=reference
        )
        if conflicts:
            raise ValueError(
                "verification reference does not match the bound verification: "
                + ", ".join(conflicts)
            )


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
        if reference is not None:
            if reference.classification != "UNKNOWN":
                raise ValueError(
                    "an UNKNOWN outcome cannot carry a verification reference "
                    f"classified {reference.classification!r}"
                )
            if reference.execution_id != execution_id:
                raise ValueError(
                    "verification reference belongs to another execution"
                )
            if reference.attempt_id != attempt_id:
                raise ValueError("verification reference belongs to another attempt")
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


def _materialize_audit_details(value: object) -> object:
    """Normalize audit detail input into sorted, duplicate-free immutable pairs.

    Accepts a mapping or a sequence of pairs at the input boundary and never
    mutates or lower-cases a caller's key: an invalid key is rejected later by
    the after-model validator rather than silently normalized into a different
    name.
    """
    if isinstance(value, Mapping):
        items: list[object] = list(value.items())
    elif isinstance(value, (list, tuple)):
        items = list(value)
    else:
        raise ValueError(
            "audit details must be a mapping or a sequence of key/value pairs"
        )
    pairs: list[tuple[str, Any]] = []
    for item in items:
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise ValueError(
                "each audit detail entry must be exactly one key and one value"
            )
        key, detail_value = item
        if not isinstance(key, str):
            raise ValueError("audit detail keys must be strings")
        pairs.append((key, detail_value))
    pairs.sort(key=lambda pair: pair[0])
    keys = [key for key, _detail_value in pairs]
    if len(set(keys)) != len(keys):
        raise ValueError("audit detail keys must be unique")
    return tuple(pairs)


class AuditEvent(ImmutableContract):
    """Validated, bounded audit content with an integrity checksum.

    ``details`` is a sorted tuple of immutable key/value pairs, never a mutable
    mapping: a frozen model would otherwise still expose a dictionary whose
    contents could change without recomputing ``event_sha256``. Values stay
    scalar and bounded; nested lists or mappings are rejected.

    Typed provenance fields (operation/verifier versions, source snapshot
    digests, fencing token, and hashed idempotency references) are optional
    because not every event carries them, and every one is covered by the same
    canonical checksum. Raw idempotency keys, credentials, provider payloads,
    exception text, and arbitrary user text are never stored here.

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
    fencing_token: StrictInt | None = Field(default=None, ge=0, le=INT_BOUND)
    operation_id: OperationId | None = None
    operation_version: StrictInt | None = Field(default=None, ge=1, le=INT_BOUND)
    verifier_strategy_id: Identifier | None = None
    verifier_strategy_version: StrictInt | None = Field(
        default=None, ge=1, le=INT_BOUND
    )
    source_snapshot_id: Identifier | None = None
    source_snapshot_sha256: Sha256Hex | None = None
    source_digests: SourceSnapshotDigests | None = None
    request_idempotency_key_sha256: Sha256Hex | None = None
    execution_idempotency_key_sha256: Sha256Hex | None = None
    policy_version: PolicyVersion | None = None
    state_before: StateToken | None = None
    state_after: StateToken | None = None
    reason_code: ExecutionErrorCode | None = None
    details: Annotated[
        tuple[tuple[AuditDetailKey, AuditDetailValue], ...],
        BeforeValidator(_materialize_audit_details),
    ] = Field(default_factory=tuple, max_length=MAX_AUDIT_DETAILS)
    event_sha256: Sha256Hex

    @model_validator(mode="after")
    def _validate_audit_event(self) -> AuditEvent:
        previous_key: str | None = None
        for key, _detail_value in self.details:
            if not _is_parameter_name(key):
                raise ValueError(
                    f"audit detail key {key!r} is not a bounded lowercase token"
                )
            folded = key.casefold()
            if any(token in folded for token in _SENSITIVE_DETAIL_KEY_TOKENS):
                raise ValueError(
                    f"audit detail key {key!r} may name a secret or credential"
                )
            if previous_key is not None and previous_key >= key:
                raise ValueError(
                    "audit details must be sorted by key without duplicates"
                )
            previous_key = key
        self._validate_provenance_pairs()
        _assert_contract_hash(
            self, hash_field="event_sha256", record_type=_AUDIT_RECORD_TYPE
        )
        return self

    def _validate_provenance_pairs(self) -> None:
        """Reject incomplete typed provenance field pairs."""
        if (self.operation_id is None) != (self.operation_version is None):
            raise ValueError(
                "audit operation_id and operation_version must appear together"
            )
        if (self.verifier_strategy_id is None) != (
            self.verifier_strategy_version is None
        ):
            raise ValueError(
                "audit verifier strategy ID and version must appear together"
            )
        if (self.source_snapshot_id is None) != (
            self.source_snapshot_sha256 is None
        ):
            raise ValueError(
                "audit source snapshot ID and digest must appear together"
            )
        if self.source_digests is not None and self.source_snapshot_id is None:
            raise ValueError(
                "audit source digests require a source snapshot reference"
            )
        if self.fencing_token is not None and self.execution_id is None:
            raise ValueError(
                "an audit fencing token requires the execution it fences"
            )


def seal_audit_event(**payload: Any) -> AuditEvent:
    """Build an audit event and compute its integrity checksum.

    ``details`` is materialized into its canonical sorted tuple form before the
    digest is computed, so the sealed hash is over the exact immutable content
    the record stores and is independent of the caller's input ordering.
    """
    if "details" in payload:
        payload["details"] = _materialize_audit_details(payload["details"])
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
                "target_version": target.target_version,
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
    "AuditDetailKey",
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
    "PostconditionStatus",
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
    "validate_verification_binds_intent",
    "verification_reference_conflicts",
    "verification_reference_from",
]
