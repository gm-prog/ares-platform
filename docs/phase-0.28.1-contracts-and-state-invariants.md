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
- `ActorContext.authenticated` is fixed to `True` and `identity_source` to `"trusted_identity_provider"`. No proposal or approval contract has an `approver_id`, `actor_id`, `username`, `email`, or role field; approvals carry a trusted `ActorContext`.
- `ExecutionProfile` is `"simulation_only"` on intents, proposals (through the intent), approvals, executions, and registry entries.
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

## 5. Capability separation

The protocols are contracts only; no implementation exists. `ReconciliationDependencies` is a frozen, closed container with exactly `target_reader`, `reconciliation_store`, `clock`, and `audit_appender`. `ReconciliationStore` exposes read access plus reconciliation-record writes and cannot touch the original execution outcome, create attempts, dispatch, or return a generic store handle. Tests assert the exact field and method surface, including rejection of an injected dispatcher.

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

## 8. Next milestone

Phase 0.28.2 (versioned persistence, source snapshots, and request idempotency) remains unauthorized until reviewed. Nothing here should be treated as evidence that execution is permitted.
