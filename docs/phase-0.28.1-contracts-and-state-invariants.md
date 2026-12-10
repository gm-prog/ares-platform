# Phase 0.28.1 — Contracts, Canonicalization, and State Invariants

Status: implemented as a contracts-and-invariants milestone. No execution capability exists.  
Scope authority: ARES Phase 0.28 Controlled Execution Architecture (Part II of the implementation packet).  
Baseline: `main` at `418b8c3783dba79c09b8ac7ceda850ad48743c93` (Phase 0.27 merge).

> ARES must never confuse a plan with permission, permission with dispatch, dispatch with effect, or effect with independently verified success.

## 1. What this milestone adds

Six dependency-light modules under `services/incident_service/`:

| Module | Responsibility |
| --- | --- |
| `execution_contracts.py` | Strict versioned contracts for source snapshots, identity, operation intent and proposals, approvals, attempts, verification, execution outcome, reconciliation, audit, bounded errors, and both idempotency layers. |
| `execution_canonical.py` | Pure `ARES-CANONICAL-JSON-V1` normalization, encoding, and domain-separated hashing with golden vectors. |
| `execution_state.py` | Pure transition validation for proposal lifecycle, execution phase/outcome, and reconciliation lifecycle/resolution, plus cross-record invariants. |
| `execution_policy.py` | Exact policy-version equality and reapproval predicates. |
| `execution_capabilities.py` | `IdentityProvider`, `OperationDispatcher`, `TargetReader`, `Verifier`, `AuditAppender`, and `ReconciliationStore` Protocols, plus the closed reconciliation dependency set. |
| `operation_registry.py` | Typed operation parameter schema and registry-entry shape; no executable registration. |

`execution_canonical.py` has no dedicated row in the architecture's module table because the table assigns canonicalization to provenance. It is split out here so proposal, parameter, verification, audit, and idempotency hashes share one explicitly versioned helper instead of importing provenance code that does not exist yet.

## 2. Trust boundaries encoded in contracts

- `SourceSnapshotReference.hashes_computed_by` is fixed to `"server"`. `SourceHashClaim.claim_source` is fixed to `"client"`, and claims are compared with `hash_claim_conflicts()` only after server reconstruction. A client value can never become authoritative.
- **`ActorContext` is data, not proof.** `authenticated=True` and `identity_source="trusted_identity_provider"` are validated contract fields, not evidence that a trusted provider created the object. Pydantic validation and `frozen=True` do not authenticate a caller and cannot make client-controlled JSON trustworthy. A future coordinator may accept an `ActorContext` only from a trusted, server-side `IdentityProvider` implementation constructed after authentication and authorization; untrusted request JSON must never be deserialized directly into a privileged context. No `IdentityProvider` is implemented in Phase 0.28.1, and no proposal or approval contract has an `approver_id`, `actor_id`, `username`, `email`, or role field.
- `ExecutionProfile` is `"simulation_only"` on intents, proposals (through the intent), approvals, executions, and registry entries. This is enforced, not conventional: `OperationIntent`, `OperationApproval`, and `OperationRegistryEntry` each reject any target or `allowed_environments` value other than `"simulation"`, and the registry rejects duplicate environment entries. The broad `Environment` type stays available for read-only observation and reference records.
- `AuditEvent.details` is a sorted tuple of immutable `(key, value)` pairs, never a mutable mapping, so a frozen event cannot change content without invalidating `event_sha256`. Scalar bounded values only; duplicate, non-normalized, non-ASCII, sensitive, malformed, and nested entries are rejected.
- `OperationProposal` verifies that its canonical hash recomputes from its content, and `OperationIntent` verifies `parameters_sha256` against the canonical parameter body. Parameter values are a sorted tuple of immutable `(name, value)` pairs, so ordering cannot change the hash and the intent cannot be mutated in place.
- Client-supplied Unix timestamps are rejected; timestamps must be timezone-aware values or explicit ISO 8601 strings.

## 3. ARES-CANONICAL-JSON-V1

Implemented rules:

- UTF-8 output; NFC normalization of strings and object keys.
- Normalized-key collisions are rejected, never merged.
- Object keys sorted lexicographically after normalization; array order preserved.
- All contract defaults materialized before hashing; explicit `null` distinct from omission.
- Enums are declared plain strings (existing repository convention), so exact values serialize.
- Timestamps must be timezone-aware and render as fixed-width RFC 3339 UTC ending in `Z`, with microseconds.
- Bounded integers or strings only; binary floats (including NaN and infinities) are rejected.
- Compact encoding with no insignificant whitespace.
- Hash domain separation includes `ARES-CANONICAL-JSON-V1`, the record type, and the contract version.

Phase 0.28.1 declares no decimal quantities; if one is later introduced, it must be a bounded integer in declared units or a canonical decimal string, never a binary float.

Golden vectors, NFC equivalence, collision rejection, timestamp normalization, null/default behavior, float rejection, and domain separation are tested in `test_execution_canonical.py`.

**Existing hashes are unchanged.** Phase 0.25 evidence, Phase 0.26 investigation, and Phase 0.27 plan serialization still use their existing unversioned compact JSON helpers. `test_execution_scope_guards.py` recomputes those digests with the documented formulas and proves the new domain-separated hash never reinterprets them.

## 4. State invariants

`execution_state.py` is pure and raises `InvalidStateTransition` with a stable, bounded message.

- Proposal: `PROPOSED → AWAITING_APPROVAL | BLOCKED | CANCELLED`; `AWAITING_APPROVAL → APPROVED | BLOCKED | CANCELLED`; `APPROVED`, `BLOCKED`, and `CANCELLED` are terminal.
- Execution: `PREFLIGHT → EXECUTING` requires a committed attempt marker; `EXECUTING → VERIFYING` requires the marker; `EXECUTING → TERMINAL/UNKNOWN` is the only terminal path from `EXECUTING`; `VERIFYING → TERMINAL/{SUCCEEDED, FAILED, PARTIAL, UNKNOWN}`. There is no `PREFLIGHT → FAILED` or `EXECUTING → FAILED` path.
- `BLOCKED` and `CANCELLED` are pre-attempt only. `UNKNOWN` requires an attempt marker. `SUCCEEDED`, `FAILED`, and `PARTIAL` require an independent verification reference whose classification equals the outcome.
- `TERMINAL` is immutable; a terminal outcome is set once.
- Reconciliation: `PENDING → IN_PROGRESS | COMPLETED`, `IN_PROGRESS → COMPLETED`, `COMPLETED` terminal. A resolution exists only for `COMPLETED` reconciliation of an `UNKNOWN` execution and never rewrites the original outcome.
- Cancellation and attempt creation are mutually exclusive; an execution must use the approval's reserved execution ID.
- `validate_approval_binds_proposal()` compares every explicit approval field with the proposal intent, and `verification_reference_conflicts()` proves a retained reference matches its full verification record.
- Policy requires exact version equality; any change requires a new proposal and approval.

### Approval authorization binding

`OperationApproval`'s own model validator (not a later helper) enforces: exact `authorization.policy_version == approval.policy_version`; complete `authorization.actor == approver` equality across actor ID, type, identity provider, identity source, authenticated flag, roles, authentication timestamp, and expiry; `authenticated_at <= decided_at <= approved_at`; `expires_at > approved_at`; a decision and approval that both predate actor expiry; and `approval.expires_at <= approver.expires_at`. A staging/production target is rejected at construction, so an approval record can never represent authorization for a real environment.

### Verification binding and tri-state results

`ExecutionVerification` validates its internal consistency only. Per-postcondition results carry an explicit tri-state `status` (`SATISFIED`, `NOT_SATISFIED`, `INCONCLUSIVE`), and `ObservedTargetState` marks `target_version_readable`/`current_marker_readable` so a genuinely absent marker (readable `None`) is distinct from an unreadable one. An unreadable field must be `INCONCLUSIVE`; it can never be recorded as a known failure. `SUCCEEDED`/`FAILED` require every required postcondition to be observed conclusively (`FAILED` with all not satisfied), `PARTIAL` requires a genuine mixed conclusive set, and `UNKNOWN` requires at least one real inconclusive required postcondition plus a reason.

Binding a verification to the approved intent is an explicit pure cross-record API, `validate_verification_binds_intent(verification=..., intent=..., execution_id=..., attempt_id=..., reference=...)`. It rejects execution/attempt, operation and version, **target type/ID/environment/target_version**, verifier strategy, required-postcondition-set, postcondition-field/expected-value, and observed-value drift; re-derives each status from `after_observation` and the approved `equals` comparison; re-derives the classification; re-asserts the verification hash; and compares every `VerificationReference` field when one is supplied. Binding a verification to the approved intent is an explicit pure cross-record API,
`validate_verification_binds_intent(verification=..., intent=..., execution_id=..., attempt_id=..., reference=...)`.
It rejects execution/attempt, operation and version, **target type/ID/environment/target_version**,
verifier strategy, required-postcondition-set, postcondition-field/expected-value, and observed-value drift;
re-derives each status from `after_observation` and the approved `equals` comparison;
re-derives the classification; re-asserts the verification hash; and compares every
`VerificationReference` field when one is supplied.

- verification.target binds exact target type, ID, environment, and approved target version.
- If before_observation is present and its target version is readable, that version must equal
  the approved target version.
- If the before-observation version is unreadable or the observation is absent, this binding
  helper makes no claim that the target-version precondition was observed or satisfied; preflight
  validation remains separate.
- after_observation.target_version is post-operation state. It may differ from the approved
  pre-dispatch version when the approved target-version postcondition expects that change, and it
  is checked against that postcondition.
- This helper does not validate incident version/status preconditions because those values are
  not part of its observation input. `ExecutionOutcomeRecord` stores only the reference, so a future coordinator must retain the validated verification record and call this API before deriving the terminal reference.

- For an `UNKNOWN` outcome, an attempt is mandatory and an optional `verification_reference` must itself be classified `UNKNOWN` and belong to the same execution and attempt; verified references are rejected. The rule is shared by `ExecutionRecord` and `ExecutionOutcomeRecord`.
- Reconciliation cannot rewrite a terminal outcome or its original evidence.

## 5. Capability separation

The protocols are contracts only; no implementation exists. `ReconciliationDependencies` is a frozen, closed container with exactly `target_reader`, `reconciliation_store`, `clock`, and `audit_appender`. `ReconciliationStore` exposes read access plus reconciliation-record writes and cannot touch the original execution outcome, create attempts, dispatch, or return a generic store handle. Tests assert the exact field and method surface, including rejection of an injected dispatcher.

**A Protocol is a shape, not a sandbox.** Conformance is structural `typing` subtyping: it checks capability shape and makes dependencies explicit for in-process composition. It does not sandbox an object, enforce method-level isolation, or prove an object cannot expose more capabilities. One test object implements both `TargetReader` and `OperationDispatcher`, and `ReconciliationDependencies` still accepts it as `target_reader`; the container limits only the declared reference set and rejects an extra `dispatcher=` field. Stronger isolation requires narrow coordinator-owned wrappers or a separate process/service boundary with OS/runtime isolation, which Phase 0.28.1 does not build.

## 5a. Idempotency and audit provenance

`execution_idempotency_key_sha256()` hashes exactly the immutable execution intent: execution ID, approval ID, operation ID and version, the target identity including `target_version`, and the canonical parameter digest. Attempt, lease, worker, retry, and attempt-time details are not inputs and the helper's signature does not accept them. `ExecutionIdempotencyKey` and `build_execution_idempotency_key()` derive the same payload through that one helper.

`AuditEvent` additionally carries bounded, optional, typed provenance: `operation_version`, `verifier_strategy_id`/`verifier_strategy_version`, `source_snapshot_id`/`source_snapshot_sha256`/`source_digests` (existing digest contracts, never source bodies), `fencing_token` (non-negative strict integer), and hashed `request_idempotency_key_sha256`/`execution_idempotency_key_sha256`. Paired fields must appear together, a fencing token requires its execution, digest fields accept only SHA-256 hex (never raw keys), and every new field is covered by `event_sha256`.

## 6. Explicit exclusions

Phase 0.28.1 does **not** add:

- database schema changes, `store.py` changes, migrations, persistence, or SQL;
- proposal/approval persistence or approval consumption;
- HTTP mutation routes (no proposal, approval, cancel, run, recovery, or reconciliation endpoint);
- identity-provider, policy-engine, adapter, simulated target, dispatch, verifier, recovery worker, queue, or reconciliation service implementations;
- executable registry registration (`REGISTERED_OPERATIONS` is empty and `REGISTRY_EXECUTION_ENABLED` is `False`);
- real provider integrations or any real-world mutation capability;
- changes to Phase 0.25/0.26/0.27 contracts, behavior, or hashes.

`RemediationPlan` and `RemediationPlanStep` remain non-executable (`remediation_authorized=False`, `execution_allowed=False`).

## 7. Verification

Focused suites:

```bash
python -m pytest services/incident_service/test_execution_contracts.py \
  services/incident_service/test_execution_canonical.py \
  services/incident_service/test_execution_state.py \
  services/incident_service/test_execution_capabilities.py \
  services/incident_service/test_execution_scope_guards.py
python -m ruff check services/ scripts/
python -m pytest
```

The existing import-allowlist test in `test_incident_service.py` now permits the standard-library `unicodedata` module, which NFC normalization requires. No forbidden import, model/executor call, or behavior boundary is relaxed.

`test_execution_state.py` derives its expected proposal and reconciliation transition sets, and its state-name vocabulary, from the documented state machine as literal values in the test module. It never imports the implementation's transition tables as the oracle, so a wrong implementation table cannot validate itself; an AST check guards against reintroducing that import. Public state-name constants are compared separately, which checks vocabulary without supplying the expected transitions.

## 8. Next milestone

Phase 0.28.2 (versioned persistence, source snapshots, and request idempotency) remains unauthorized until reviewed. Nothing here should be treated as evidence that execution is permitted.
