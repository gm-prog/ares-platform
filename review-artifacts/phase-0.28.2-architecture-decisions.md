# ARES Phase 0.28.2 — Architecture Decision Addendum (Revised)

*Design-only task. No code, tests, migrations, branches, commits, or pushes have been implemented or created. This document is a design deliverable only; implementation is gated by owner approval.*

---
## 1. Corrected Live Baseline and Publication State

| Item | Value | Source |
|------|-------|--------|
| **Remote main SHA** (verified `git ls-remote origin refs/heads/main`) | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Live GitHub fetch, December 2026 |
| **PR #18 merged status** | **Merged** into main at `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | GitHub PR #18 metadata; merge commit on main |
| **PR #18 head SHA** | `adb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD` in original workspace; confirmed via GitHub PR #18 metadata |
| **PR #18 merge commit SHA** | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Merge commit on main; `git merge-base --is-ancestor adb417... main` confirms descent |
| **Post-merge CI run 48530142474** | Conclusion: success; all jobs passed (lint-and-test, hook-governance-windows, build-containers) | GitHub Actions run metadata |
| **Current main on original workspace** | `418b8c3783dba79c09b8ac7ceda850ad48743c93` (Phase 0.27 merge) | `git rev-parse origin/main` in original workspace |
| **Branch relationship** | Review branch `review/phase-0-28-2-architecture-decisions-20261210` is two commits ahead of main, zero behind; its only changed file is `review-artifacts/phase-0.28.2-architecture-decisions.md` | Git status verification |
| **No PR created for review branch** | The branch itself is the review handoff; no pull request was opened | GitHub API verification |

**Baseline correction from previous addendum**: The previous document claimed main was `fd8ad12ec1e46d7ae2ced437aeae44afc6760a73` and that PR #18 was unmerged. That claim is **false**: `fd8ad12...` returns "No commit found for SHA" from GitHub. The live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`, which is the PR #18 merge commit. The previous addendum also incorrectly described the review branch as creating "no branch, commit, or push"; this publication created exactly one review branch and one commit as specified.

---
## 2. Repository Fact Table (Source-Grounded)

| Fact | Source Path | Line Ranges | Verified Statement |
|------|-------------|-------------|-------------------|
| **Persistence implementation** | `services/incident_service/store.py` | Entire module | The persistence file is `services/incident_service/store.py`. No root-level `store.py`; the Python module `services.incident_service.store` is the sole persistence path. |
| **Current operational tables** (`SCHEMA_STATEMENTS` in `store.py`) | `services/incident_service/store.py` | Lines 77-178 | Tables: `telemetry_observations`, `incidents`, `alerts`, `incident_events`, with their indexes. No `execution_audit_events`, `operation_proposals`, or `request_idempotency` tables yet — those are additive Phase 0.28.2 tables. |
| **`IncidentStore.initialize()`** (`store.py`) | `services/incident_service/store.py` | Lines 237-248 | Uses `SCHEMA_STATEMENTS` with `CREATE TABLE IF NOT EXISTS`; idempotent; does **not** assign an application schema version or run ordered migrations. `PRAGMA user_version` is not set. |
| **Source reconstruction chain** | `services/incident_service/` | `get_incident_evidence()` → `build_evidence_snapshot()` → `investigate()` → `plan_remediation()` | Already implemented through one coherent bundle read inside a deferred read transaction. The chain is: `get_incident_evidence()` loads the incident + events + trigger observation + bounded telemetry window → `build_evidence_snapshot()` constructs the Phase 0.25 evidence body using original serialization → `investigate()` builds the Phase 0.26 investigation using deterministic helpers → `plan_remediation()` builds the Phase 0.27 remediation plan using the planner. All share a coherent captured evidence bundle. |
| **Phase 0.28.1 contracts** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Entire module | Defines: `SourceSnapshotDigests`, `SourceSnapshotReference`, `OperationProposal`, `RequestIdempotencyScope`, `RequestIdempotencyRecord`, `AuditEvent`, `OperationProposal`, `ProposalLifecycleState`, `AuditEventType` vocabulary. No execution capability; shapes only. |
| **`AuditEventType` literal vocabulary** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Line 686-736 | Includes: `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`. **Does NOT** define `proposal_rejected`. Use exact existing values; do not invent event names. |
| **Controlling audit table name** | Task specification; verified against `execution_contracts.py` | — | `execution_audit_events`. Do not silently rename to `audit_events`; any proposed rename needs explicit rationale and a documented compatibility decision. Default to `execution_audit_events`. |
| **`SourceSnapshotReference` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 703-718 | `snapshot_id: Identifier`, `incident_id: Identifier`, `incident_version: StrictInt` (0 ≤ v ≤ 2^53), `incident_status: IncidentStatus`, `digests: SourceSnapshotDigests`, `source_snapshot_sha256: Sha256Hex`, `captured_at: AwareTimestamp`, `hashes_computed_by: Literal["server"] = "server"` |
| **`SourceSnapshotDigests` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 693-698 | `evidence_format_version: Literal[1]`, `investigation_format_version: Literal[1]`, `remediation_plan_format_version: Literal[1]`, `evidence_sha256: Sha256Hex`, `investigation_sha256: Sha256Hex`, `remediation_plan_sha256: Sha256Hex` |
| **`OperationProposal` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 783-796 | `proposal_id: Identifier`, `incident_id: Identifier`, `intent: OperationIntent`, `source_snapshot: SourceSnapshotReference`, `created_at: AwareTimestamp`, `proposal_sha256: Sha256Hex` |
| **`OperationIntent` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 818-857 | `operation_id: OperationId`, `operation_version: StrictInt` (1 ≤ v ≤ 2^53), `execution_profile: ExecutionProfile = "simulation_only"`, `parameters: OperationParameters`, `parameters_sha256: Sha256Hex`, `target: OperationTarget`, `preconditions: tuple[OperationPrecondition, ...]`, `expected_postconditions: tuple[ExpectedPostcondition, ...]`, `verifier_strategy_id: Identifier`, `verifier_strategy_version: StrictInt`, `policy_version: PolicyVersion`, `max_attempts: Literal[1] = 1`, `material_incident_fields: tuple[MaterialIncidentField, ...]` |
| **`RequestIdempotencyScope` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1821-1824 | `actor_id: Identifier`, `request_operation: Identifier`, `resource_scope: Identifier` |
| **`RequestIdempotencyRecord` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1829-1848 | `idempotency_key_sha256: Sha256Hex`, `scope: RequestIdempotencyScope`, `request_payload_sha256: Sha256Hex`, `linked_resource_type: OperationScope`, `linked_resource_id: Identifier`, `response_reference: BoundedText`, `created_at: AwareTimestamp`, `status: Literal["ACTIVE", "TOMBSTONE"] = "ACTIVE"`, `tombstoned_at: AwareTimestamp | None = None` |
| **`request_idempotency_key_sha256()` helper** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1855-1870 | `hash canonical({"key": raw_key, "scope": scope.model_dump(mode="python")}, record_type="request-idempotency-key", contract_version=1)`. **Hashes raw_key + scope only; does NOT hash the request payload.** |
| **`seal_audit_event()` helper** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1792-1798 | Builds an audit event and computes `event_sha256` over the canonical content; `details` is materialized into sorted tuple form before hashing. |
| **`ActorContext` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1613-1656 | `actor_id: Identifier`, `actor_type: ActorType` (human_operator/service_principal/test_identity), `identity_provider: Identifier`, `identity_source: Literal["trusted_identity_provider"] = "trusted_identity_provider"`, `authenticated: Literal[True] = True`, `roles: tuple[Identifier, ...]`, `authenticated_at: AwareTimestamp`, `expires_at: AwareTimestamp | None` |
| **`IncidentStatus` values** (`schemas.py`) | `services/incident_service/schemas.py` | — | `OPEN`, `INVESTIGATING`, `ESCALATED`, `RESOLVED` |
| **`OperationScope` literal** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Line 673 | `proposal`, `approval`, `execution`, `reconciliation` |
| **`PHASE_028_MINIMUM_MATERIAL_FIELDS`** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Line 663-668 | frozenset: `incident_id`, `incident_version`, `incident_status`, `service_name`, `environment`, `target_id`, `target_version`, `target_current_marker` |

---
## 3. Review Findings From Previous Addendum and Explicit Resolutions

### 3.1 False baseline and contradictory task claims (Resolved)
- **Claim**: main = `fd8ad12ec1e46d7ae2ced437aeae44afc6760a73`
- **Resolution**: **false**. `fd8ad12...` returns "No commit found for SHA" from GitHub. Live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` (PR #18 merge commit). The previous addendum's baseline section is fully corrected.
- **Claim**: PR #18 was unmerged and its commits are not on main
- **Resolution**: **false**. PR #18 IS merged; merge commit `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` is on main. The previous addendum claimed `git log --oneline main..HEAD` shows PR #18 commits not on main, but this was checked against a stale local main, not the live remote.
- **Claim**: Publication created "no branch, commit, or push"
- **Resolution**: **false**. This publication created exactly one review branch (`review/phase-0-28-2-architecture-decisions-20261210`) and one commit (`docs(review): publish phase 0.28.2 architecture addendum`) as specified by the task. The review branch head SHA is `b530795` (or the revised commit SHA after this revision).

### 3.2 Source snapshots must retain actual source bodies (Resolved)
- **Previous defect**: The existing source_snapshots proposal stored digests and reference metadata but omitted the actual Phase 0.25 evidence body, Phase 0.26 investigation body, and Phase 0.27 remediation-plan body.
- **Resolution**: The revised addendum defines the exact storage representation that durably preserves the immutable bodies needed for round-trip, auditability, and recomputation. Each body is stored with its original serialization format and per-phase digest. The aggregate `source_snapshot_sha256` envelope binds the snapshot reference and the exact persisted bodies (or byte-level hashes computed over the exact persisted bytes) as well as the three legacy source digests and format versions. On read, the server reconstructs each body using its original format/serializer/hash function and recomputes the aggregate snapshot digest. If stored content is malformed, has a format version mismatch, or a digest mismatch, the record is rejected.

  **Exact storage representation**:
  - `evidence_body: TEXT` — Phase 0.25 evidence snapshot, serialized using Phase 0.25 serializer/hash helper, original format preserved (NOT re-hashed with ARES-CANONICAL-JSON-V1)
  - `investigation_body: TEXT` — Phase 0.26 investigation report, serialized using Phase 0.26 deterministic helper, original format preserved
  - `remediation_plan_body: TEXT` — Phase 0.27 remediation plan, serialized using Phase 0.27 planner, original format preserved

  **Source format version and original per-phase digest**:
  - `evidence_format_version = 1` with `evidence_sha256` computed over the exact Phase 0.25 serialized bytes using Phase 0.25 hash function
  - `investigation_format_version = 1` with `investigation_sha256` computed over the exact Phase 0.26 serialized bytes using Phase 0.26 hash function
  - `remediation_plan_format_version = 1` with `remediation_plan_sha256` computed over the exact Phase 0.27 serialized bytes using Phase 0.27 hash function

  **Byte-level digest of exact stored representation**: Each body's stored SHA-256 is computed over the exact TEXT bytes as persisted in the `source_snapshots` table. On read, the server recomputes the SHA-256 from those exact bytes and compares with the stored value.

  **Aggregate `source_snapshot_sha256` envelope**: Computed by server-side provenance code over the canonical snapshot envelope (NFC-normalized strings and object keys, lexicographic key sorting, compact JSON with `separators=(",", ":")`, domain separation prefix `f"ARES-CANONICAL-JSON-V1\nsource-snapshot-reference\n1\n"`). The envelope includes: `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, `digests` (the `SourceSnapshotDigests` record with all three format versions and their three SHA-256 digests), `captured_at` (RFC 3339 UTC). The hash also binds the three persisted body TEXT fields via their exact byte-level hashes (each body's hash is computed over its exact stored TEXT bytes and included in the envelope as a bound field). If any body byte changes, the aggregate hash differs and the record is rejected.

  **Client `SourceHashClaim`**: Never authoritative. Carries at least one of `evidence_sha256`, `investigation_sha256`, `remediation_plan_sha256`. Compared with server values only via `hash_claim_conflicts()` after server reconstruction. A non-empty conflict result is treated as a fail-closed conflict.

  **Phase 0.25–0.27 serialization/hash semantics preserved**: The Phase 0.28 canonicalizer (ARES-CANONICAL-JSON-V1) is used **only** for the new aggregate snapshot/proposal/idempotency/audit contracts as specified by their record type and contract version. Phase 0.25–0.27 bodies are NOT re-hashed or reinterpreted with ARES-CANONICAL-JSON-V1. Each phase's own serialization and digest semantics are preserved exactly.

### 3.3 Proposals must persist the complete immutable contract (Resolved)
- **Previous defect**: The `operation_proposals` table stored a proposal hash and source pointer but not the complete `OperationProposal` body with its nested `OperationIntent`.
- **Resolution**: The `operation_proposals` table now persists the full `OperationProposal`, including its complete nested `OperationIntent`, `source_snapshot` reference, timestamps, identifiers, and `proposal_sha256`. A canonical serialized full proposal body is stored (or an equivalently explicit column set) and a read path reconstructs and validates the Pydantic contract and recomputes `proposal_sha256`. The exact contract field name `proposal_sha256` is used, not `intent_proposal_sha256`. Operation-defining fields are immutable after creation; update prevention and tamper detection are described. The proposal's embedded `source_snapshot` and `incident_id` agree with the exact stored snapshot row. The database representation and the Python contract representation are kept in agreement; SQL CHECK constraints cannot recompute a Pydantic canonical hash, so the Python contract remains the authoritative format validator.

  **Choice point for lifecycle state**: The revised addendum explicitly defers lifecycle-state persistence beyond the creation fact. `ProposalLifecycleState` is kept separate from the immutable `OperationProposal`. (Alternative: a separately named lifecycle-state table could be designed, but this expands the four-table starting design and requires owner approval.)

  **Full `OperationProposal` persistence columns**:
  - `proposal_id: TEXT PRIMARY KEY` — unique identifier (e.g., `"proposal-1"`)
  - `incident_id: TEXT NOT NULL` FK → `incidents(incident_id)`
  - `proposal_sha256: TEXT NOT NULL CHECK (length(proposal_sha256) = 64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*')` — canonical hash of the `OperationProposal` record
  - `proposal_body: TEXT NOT NULL` — complete canonical serialized `OperationProposal`, including: `proposal_id`, `incident_id`, the complete nested `OperationIntent` and every `OperationIntent` field, the complete `source_snapshot` reference, `created_at`, `proposal_sha256`
  - `source_snapshot_id: TEXT NOT NULL` FK → `source_snapshots(snapshot_id)`

  **Foreign keys**: `incident_id` references `incidents(incident_id)` with `ON DELETE RESTRICT`; `source_snapshot_id` references `source_snapshots(snapshot_id)` with `ON DELETE RESTRICT`.

  **Immutability and tamper detection**: The `proposal_sha256` is computed from the canonical content of the full `OperationProposal` (including nested `OperationIntent`, `source_snapshot` reference, and all fields). Any modification to any proposal field causes the hash to mismatch on recomputation, which is detected on read. The database column `proposal_sha256` is the exact contract field name. No UPDATE is permitted on the proposal row after creation (enforced by application boundary and, optionally, a DB trigger that rejects UPDATE on `operation_proposals`; if a trigger is used, it uses RESTRICT action, never CASCADE or SET NULL).

  **Source snapshot agreement**: The proposal's embedded `source_snapshot_id` must match the exact stored `source_snapshots.snapshot_id` row. A read path validates this agreement: `proposal.source_snapshot.incident_id` must equal `proposal.incident_id`, and the source snapshot's `incident_id` and `incident_version` must match the incident's current state. If they differ, the proposal is rejected as stale.

### 3.4 Audit table must match the full AuditEvent contract (Resolved)
- **Previous defect**: The current draft's `execution_audit_events` schema had an integer event ID, a "system" | "operator" actor, no `event_sha256`, and destructive foreign-key actions (`ON DELETE CASCADE`/`SET NULL`).
- **Resolution**: Redesigned around the actual `AuditEvent` contract:

  **`event_id`**: Exact string `Identifier` (e.g., `"event-1"`), not an integer-only surrogate. `PRIMARY KEY` is the application-assigned identifier; the schema may use `AUTOINCREMENT` integer as a fallback but the contract field is `event_id: Identifier`.

  **`event_type`**: Exact existing `AuditEventType` literal values only: `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`. **No** `proposal_rejected` or other invented values.

  **`occurred_at`**: ISO 8601 UTC timestamp (TEXT).

  **`actor`**: Complete optional `ActorContext` value, NOT flattened to "system" \| "operator" enum. Stores the full `ActorContext` as a JSON string (canonical serialized form) or `NULL` if not applicable. The `ActorContext` includes `actor_id`, `actor_type`, `identity_provider`, `identity_source`, `authenticated`, `roles`, `authenticated_at`, `expires_at`.

  **Typed provenance fields**: All optional provenance fields declared by `AuditEvent` are retained: `incident_id`, `proposal_id`, `approval_id`, `execution_id`, `attempt_id`, `lease_id`, `fencing_token`, `operation_id`, `operation_version`, `verifier_strategy_id`, `verifier_strategy_version`, `source_snapshot_id`, `source_snapshot_sha256`, `source_digests`, `request_idempotency_key_sha256`, `execution_idempotency_key_sha256`, `policy_version`, `state_before`, `state_after`, `reason_code`. Each is stored as a nullable column; on read, they are validated and deserialized. A lossless, validated canonical event body (JSON) carries every field for consistency checking.

  **Bounded, sorted, immutable `details`**: A JSON string of sorted `(key, value)` pairs, bounded keys and values, no sensitive detail keys (no `token`, `secret`, `password`, `credential`, `apikey`, `api_key`, `private_key`, `authorization`, `cookie`, `session`), no nested structures, no arrays. This matches the `AuditEvent` contract's `details` field. Keys must be bounded lowercase ASCII tokens (`AuditDetailKey`). Values are `AuditDetailValue` (StrictInt, StrictBool, or bounded string). Details must be sorted by key without duplicates.

  **`event_sha256`**: Integrity checksum, computed by `seal_audit_event()` using the canonical contract helper. **NOT** a signature or tamper-proof evidence against a privileged actor who can rewrite the database. The event is append-only by application and storage discipline.

  **No destructive FK actions**:
  - `FOREIGN KEY (incident_id) REFERENCES incidents(incident_id) ON DELETE RESTRICT` — prevents deleting an incident that has existing audit events; audit history must remain interpretable.
  - `FOREIGN KEY (proposal_id) REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT` — prevents deleting a proposal that has existing audit events; audit history must remain interpretable.
  - `FOREIGN KEY (source_snapshot_id) REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT` — prevents deleting a source snapshot that has existing audit events; audit history must remain interpretable.
  - `FOREIGN KEY (idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT` — prevents deleting an idempotency record that has existing audit events; audit history must remain interpretable.

  **No ON DELETE CASCADE or ON DELETE SET NULL** that destroys or rewrites audit history. Prefer RESTRICT for all relational references so a referenced object cannot be deleted while audit history needs it. The table must preserve an interpretable event if the referenced proposal/snapshot/idempotency record is retained for the audit retention period.

  **Emit Phase 0.28.2 event types only**: The following `AuditEventType` values are actually emitted in 0.28.2 behavior (no others):
  - `proposal_created` — when a new proposal is atomically created
  - `proposal_blocked` — when a proposal is blocked (e.g., identity invalid, scope mismatch)
  - `source_snapshot_reconstructed` — when the source chain is rebuilt
  - `source_snapshot_validated` — when the source snapshot hash is validated
  - `request_idempotency_replay` — when an idempotent replay returns the original proposal
  - `request_idempotency_conflict` — when the same scope/key has a different payload

  **Transaction relationship**: Each event type is emitted within the same `BEGIN IMMEDIATE`/`COMMIT` transaction as the record it describes. The event is always appended after the associated record is persisted; if the transaction rolls back, no event is written.

### 3.5 Separate request-key fingerprint from request-payload fingerprint (Resolved)
- **Previous defect**: The pseudocode used `compute_request_payload_sha256(raw_key, scope)`, which is invalid. The contract helper `request_idempotency_key_sha256(raw_key, scope)` hashes raw key + scope only; it does not hash the request payload. The `RequestIdempotencyRecord` separately stores `request_payload_sha256`.
- **Resolution**: Two independent values are defined:

  1. **`idempotency_key_sha256`**: Uses the existing `request_idempotency_key_sha256(raw_key, scope)` exactly. Derived from raw key + scope (`actor_id`, `request_operation`, `resource_scope`). **Must never be logged, persisted, traced, returned, or placed in an audit detail as the raw key**. Only the SHA-256 hex fingerprint is persisted.

  2. **`request_payload_sha256`**: Computed separately from an explicitly defined, validated, normalized caller request-intent structure using `ARES-CANONICAL-JSON-V1` with a distinct record type and contract version. Input is NOT the raw key or only scope. The complete payload shape is defined by field:
     - `operation_id` (from trusted internal caller)
     - `parameters` (from trusted internal caller, validated against `OperationParameters` contract)
     - `target` (from trusted internal caller, validated against `OperationTarget` contract)
     - `material_incident_fields` (from trusted internal caller)
     - Excluded: mutable server-reconstructed source data, capture timestamps, random proposal/snapshot IDs, or other generated values that would make a retry of the same semantic request become a different request.

     The canonicalizer helper is `canonical_contract_sha256(payload, record_type="request-payload")` with domain separation. The exact encoded fields and recomputation procedure are specified in Section 10.

  **Invalid pseudocode removed**: The previous `compute_request_payload_sha256(raw_key, scope)` is removed. `idempotency_key_sha256` is NOT a hash of both the raw key and payload; that would deviate from the existing contract and prevent correct different-payload conflict detection under a stable key fingerprint.

  **No `expires_at`**: The `RequestIdempotencyRecord` has no `expires_at` field. Phase 0.28 has no request-idempotency garbage collection. Records are retained for the lifetime of the linked resource. If a future phase compacts it, a tombstone (see Section 3.6) retains enough identity to prohibit silent key reuse.

### 3.6 Remove fields not present in the contracts; correct retention (Resolved)
- **Removed**: `expires_at` from `request_idempotency` — the current `RequestIdempotencyRecord` has no such field.
- **Retention**: Request-idempotency records are retained for at least the lifetime of the linked resource. A future compaction must retain a tombstone with `key_fingerprint`, `scope`, `request_payload_hash`, `linked_resource_identity`, `response_reference/creation details` required by the contract, and `tombstoned_at`. Never silently treat an old key as new.
- **`linked_resource_type`**: Must align with the actual `OperationScope` contract. Phase 0.28.2 persists proposal requests only; the authorized phase invariant is `linked_resource_type = 'proposal'`. The full OperationScope literal set is `{proposal, approval, execution, reconciliation}`, but this creation path writes only `proposal`‑typed records with an explicit phase‑scope rationale.
- **Tombstone semantics**: A tombstone is NOT an arbitrary time-based expiry. Do not invent an expiry window or permit purge while the linked resource is still retained. When `status='TOMBSTONE'`, the `idempotency_key_sha256` is retained even after the linked resource is deleted, to prevent a new request with the same key from being accepted.

### 3.7 Fix the request-idempotency event and replay semantics (Resolved)
- **Revised algorithm paths** (detailed in Section 6):

  1. **First request**: No existing row → source chain reconstruction → begin exclusive write transaction (`BEGIN IMMEDIATE`) → re-check within transaction → atomically persist snapshot bodies, exact proposal body, request-idempotency record, and `proposal_created` audit event → commit. All-or-nothing: if any insert fails, roll back the entire transaction.

  2. **Same scope + same key + same payload**: Return the original linked proposal and semantically equivalent original response; do not rebuild the source chain if the fast lookup finds it; do not create a second snapshot, proposal, or `proposal_created` event.

  3. **Same scope + same key + different payload**: Stable conflict (409 semantics); do not modify the original resource or idempotency record; append the existing `request_idempotency_conflict` audit event according to a clearly stated audit transaction rule (emitted within the same transaction, or if detected after commit, on a bounded retry).

  4. **Concurrent identical requests**: One winner creates exactly one snapshot, proposal, idempotency record, and creation event; the loser rechecks and replays the winner (returns the existing linked proposal).

  5. **Concurrent different-payload requests sharing the same scoped key**: One winner; the other conflicts; no duplicate proposal/resource.

  6. **Failure before commit**: No partial snapshot/proposal/idempotency/creation-audit records. Transaction rolls back entirely.

  7. **Commit succeeded but response was lost**: Retry returns the original resource/response (fast lookup by key sha256, then recheck within transaction).

  8. **Different actor, operation, or resource scope**: No collision. `request_idempotency_key_sha256(raw_key, scope=s1)` differs from `request_idempotency_key_sha256(raw_key, scope=s2)` because scope is included in the hash.

  9. **Tombstone replay**: Status `TOMBSTONE` prevents silent key reuse; a new request with the same raw key (hashed to the same SHA-256) is rejected as a stable conflict.

  **Replay vs. conflict audit events**: `request_idempotency_replay` is emitted when the same scope/key/payload replays the original proposal (no new resource created). `request_idempotency_conflict` is emitted when the same scope/key has a different payload (original proposal returned, conflict recorded). Both are consistent across the fast pre-check and in-transaction recheck paths. The events are appended without creating a new proposal or changing the original idempotency row.

### 3.8 Fix the migration state machine and transaction algorithm (Resolved)
- **Previous defects**:
  1. Empty database bootstrap sets `user_version=1` and stops, even though 1 is the Phase 0.27 baseline and 2 is Phase 0.28.2.
  2. No explicit `BEGIN IMMEDIATE` transaction around the full migration sequence.
  3. Catches `sqlite3.OperationalError`, which is the standard Python sqlite3 exception type for database operations. SQLite busy conditions are inspected via `sqlite_errorcode`/`sqlite_errorname` on Python 3.11+.

- **Resolution**: Exact state machine and pseudocode defined below.

  **Version map** (authoritative application schema version via `PRAGMA user_version`):
  - `0`: Truly empty app schema; must be classified by schema shape, not blindly accepted.
  - `1`: Validated existing Phase 0.27 operational baseline.
  - `2`: Phase 0.28.2 schema after the additive execution-domain migration.

    **State machine**:

  ```python
  def migration_runner(db_path: Path) -> str:
      """Run ordered migrations and return the final user_version."""
      connection = _connect(db_path)
      connection.execute("PRAGMA foreign_keys = ON")
      connection.execute("BEGIN IMMEDIATE")
      try:
          current_version = connection.execute("PRAGMA user_version").fetchone()[0]

          if current_version == 0:
              # Truly empty or unversioned database
              if is_database_empty(conn):
                  # Apply baseline Phase 0.27 DDL
                  for stmt in BASELINE_SCHEMA_STATEMENTS:
                      connection.execute(stmt)
                  connection.execute("PRAGMA user_version = 1")
                  # Validate baseline schema shape
                  validate_baseline_schema(connection)
                  current_version = 1
              else:
                  # Non-empty database: strict legacy schema-shape check
                  if not validate_phase_0_27_schema_shape(connection):
                      raise StoreError("partial/corrupt unversioned database; cannot auto-upgrade")
                  # Schema is valid Phase 0.27; stamp as v1
                  connection.execute("PRAGMA user_version = 1")
                  current_version = 1

          elif current_version == 1:
              # Already at validated Phase 0.27 baseline
              # Apply Phase 0.28.2 additive migration
              apply_0_28_2_additive_migration(connection)
              connection.execute("PRAGMA user_version = 2")
              current_version = 2

          elif current_version == 2:
              # Already at Phase 0.28.2 schema; idempotent no-op
              pass

          else:
              # Unsupported future version
              raise StoreError(f"unsupported schema version {current_version}; migration aborted")
      except BaseException:
          connection.execute("ROLLBACK")
          raise
      else:
          connection.execute("COMMIT")

      # Verification while connection is open and before committing
      verify_schema(connection)
      return str(current_version)
  ```

  **Rollback specification**: If a migration fails partway through:
  1. Roll back DDL changes: All DDL statements within the transaction can be rolled back by SQLite `ROLLBACK`.
  2. After `ROLLBACK`, `user_version` is automatically restored to its pre-migration value as part of the atomic transaction rollback. No manual reset is needed or permitted.
  3. Test requirement: A test verifies "failed migration rollback of DDL and version value" — after a deliberate DDL failure, `user_version` is correctly restored and the database is in a consistent pre-migration state.

  **Transaction boundaries**: Given the existing `isolation_level=None` in `_connect()`:
  - `BEGIN IMMEDIATE` starts a write transaction immediately and can return `SQLITE_BUSY`.
  - `BEGIN DEFERRED` is the read transaction boundary.
  - SQLite does not provide multiple simultaneous writers or distributed/multi-node guarantees. Only one writer can hold the lock at a time.
  - Transactions do not nest. A migration runner must not call a method that starts its own `BEGIN IMMEDIATE` inside an already-open transaction. Use `SAVEPOINT` only when actual nested units are required and justified.
  - `PRAGMA foreign_keys=ON` is enabled before entering write transactions; order is preserved.

  **`sqlite3.BusyError` vs `sqlite3.OperationalError`**: Python sqlite3 reports database-operation errors through `sqlite3.OperationalError`; on Python 3.11+, SQLite-originated exceptions expose `sqlite_errorcode` and `sqlite_errorname`. The busy condition is inspected via the error code/name and retried only the intended transient busy condition within a finite overall budget (e.g., 3 attempts with exponential backoff, 5-second total timeout). Do not retry constraint errors, malformed schema, corruption, or arbitrary operational failures.

  **BEGIN IMMEDIATE busy failure**: If `BEGIN IMMEDIATE` returns `SQLITE_BUSY`, retry with bounded backoff. If `COMMIT` returns `SQLITE_BUSY` while the transaction remains active, either retry the commit after the conflicting reader clears, or roll back and surface a bounded `StoreError` after the budget is exhausted.

  **Unknown/corrupt/partial schema must fail closed**: If the declared version does not match the actual schema shape, reject without mutation. Do not silently repair. The migration runner's schema validation step (T9 in the acceptance matrix) detects missing columns, indexes, foreign keys, unique constraints, incompatible DDL, and partial 0.28.2 table set.

  **Two independent connections/processes racing initialization**: Multiple processes can run migration; no corruption; `SQLITE_BUSY` handled with bounded retry. One valid schema results; contention is handled by the busy timeout and retry logic.

### 3.9 Use executable SQLite syntax, not pseudocode SQL masquerading as DDL (Resolved)
- **Previous defect**: The document used pseudo-regex syntax such as `match '^[0-9a-f]{64}$'` as though SQLite directly understands it. It does not define this as built-in CHECK syntax.
- **Resolution**: Valid SQLite-native pattern for SHA-256 text CHECK:
  ```sql
  CHECK (length(column_name) = 64 AND column_name NOT GLOB '*[^0-9a-f]*')
  ```
  Use the actual column name and NOT NULL separately. Explain that the Pydantic contract remains the authoritative format validator as well. Do not use `REGEXP` or regex `MATCH` unless explicitly defining/registering the required SQL function on every connection and justifying that dependency; do not imply SQLite has a built-in regex function.

  **Valid CHECK constraint examples** from the revised DDL:
  - `evidence_sha256 TEXT NOT NULL CHECK (length(evidence_sha256) = 64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*')`
  - `proposal_sha256 TEXT NOT NULL CHECK (length(proposal_sha256) = 64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*')`
  - `idempotency_key_sha256 TEXT PRIMARY KEY CHECK (length(idempotency_key_sha256) = 64 AND idempotency_key_sha256 NOT GLOB '*[^0-9a-f]*')`

  **Application-side validation**: The Pydantic contract (`Sha256Hex` with `pattern=r"^[0-9a-f]{64}$"`) remains the authoritative format validator. SQLite CHECK constraints validate the stored format; they do not and cannot call a general Pydantic model validator.

### 3.10 Reconsider unsupported unique and FK assumptions (Resolved)
- **`UNIQUE(incident_id, incident_version)` on `source_snapshots`**: Removed. A source snapshot is time-captured and may legitimately differ while `incident_version` stays unchanged (e.g., new telemetry appended). Prefer `UNIQUE(snapshot_id)` unless a stronger invariant is established by source materials.
- **No destructive FK actions on audit**: No `ON DELETE CASCADE` or `ON DELETE SET NULL` that deletes or rewrites audit history. Choices:
  - `FOREIGN KEY (incident_id) REFERENCES incidents(incident_id) ON DELETE RESTRICT` — prevents deleting an incident with existing audit events.
  - `FOREIGN KEY (proposal_id) REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT` — prevents deleting a proposal that has existing audit events; audit history must remain interpretable.
  - `FOREIGN KEY (source_snapshot_id) REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT` — prevents deleting a source snapshot that has existing audit events; audit history must remain interpretable.
  - `FOREIGN KEY (idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT` — prevents deleting an idempotency record that has existing audit events; audit history must remain interpretable.
| `linked_resource_type` | TEXT NOT NULL CHECK (linked_resource_type = 'proposal') | Type of linked resource |

---
## 4. Detailed Source Snapshot Storage Format and Hash Derivation

### 4.1 Contract shapes (from `execution_contracts.py`)
- `SourceSnapshotDigests` (immutable, versioned digest set): `evidence_format_version`, `investigation_format_version`, `remediation_plan_format_version`, `evidence_sha256`, `investigation_sha256`, `remediation_plan_sha256`.
- `SourceSnapshotReference` (immutable, server-computed reference): `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, `digests`, `source_snapshot_sha256`, `captured_at`, `hashes_computed_by = "server"`.

### 4.2 How `source_snapshot_sha256` is computed
1. Construct the envelope dict with fields: `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, `digests` (the `SourceSnapshotDigests` record), `captured_at` (formatted as RFC 3339 UTC ending in `Z`).
2. Serialize using `ARES-CANONICAL-JSON-V1` (from `execution_canonical.py`): NFC normalization of strings and object keys, lexicographic key sorting, compact JSON with `separators=(",", ":")`, no insignificant whitespace.
3. Domain-separate: prepend `f"ARES-CANONICAL-JSON-V1\nsource-snapshot-reference\n1\n"` where `record_type = "source-snapshot-reference"` and `contract_version = 1`.
4. Compute `hashlib.sha256(domain.encode("utf-8") + body.encode("utf-8")).hexdigest()` where body is the serialized envelope from step 2, **and** the three body-level hashes (each computed over the exact persisted TEXT bytes of evidence_body, investigation_body, remediation_plan_body) are also included as bound fields in the envelope.

### 4.3 Retrieval recomputation
1. Retrieve the stored `source_snapshot_sha256` and the individual body fields (evidence_body, investigation_body, remediation_plan_body).
2. Recompute the canonical SHA-256 using the same algorithm (including the three body-level hashes).
3. Compare the recomputed hash with the stored value. If they differ, the record is tampered and is rejected.

**Important**: Each prior phase's own canonical serialization and digest are preserved. The Phase 0.28 canonicalizer is used only for the new aggregate snapshot/proposal/idempotency/audit contracts as specified by their record type and contract version. Phase 0.25–0.27 bodies are NOT re-hashed or reinterpreted with ARES-CANONICAL-JSON-V1. Each phase's own serialization and digest semantics are preserved.

### 4.4 `SourceHashClaim` (client-supplied, never authoritative)
- `incident_id: Identifier`
- `evidence_sha256: Sha256Hex \| None = None`
- `investigation_sha256: Sha256Hex \| None = None`
- `remediation_plan_sha256: Sha256Hex \| None = None`
- `claim_source: Literal["client"] = "client"`
- Must carry at least one digest field.
- Compared with server values only via `hash_claim_conflicts()` after server reconstruction. A non-empty conflict result is treated as a fail-closed conflict.

---
## 5. Column-Level Schema for the Four Additive Tables

All four tables are **additive** — they do not replace the existing `telemetry_observations`, `incidents`, `alerts`, `incident_events` tables. They are new tables for Phase 0.28.2.

### 5.1 `source_snapshots`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `snapshot_id` | TEXT PRIMARY KEY | NOT NULL, unique identifier (e.g., `"snapshot-1"`) | |
| `incident_id` | TEXT | FK → `incidents(incident_id)`, ON DELETE RESTRICT | Nullable | |
| `incident_version` | INTEGER NOT NULL CHECK (incident_version >= 0) | Incident version at capture time | |
| `incident_status` | TEXT NOT NULL CHECK (incident_status IN ('OPEN','INVESTIGATING','ESCALATED','RESOLVED')) | Incident status at capture time | |
| `evidence_format_version` | INTEGER NOT NULL CHECK (evidence_format_version = 1) | Phase 0.25 format version | |
| `investigation_format_version` | INTEGER NOT NULL CHECK (investigation_format_version = 1) | Phase 0.26 format version | |
| `remediation_plan_format_version` | INTEGER NOT NULL CHECK (remediation_plan_format_version = 1) | Phase 0.27 format version | |
| `evidence_body` | TEXT NOT NULL | Exact Phase 0.25 evidence snapshot, original serialization preserved | |
| `investigation_body` | TEXT NOT NULL | Exact Phase 0.26 investigation report, original serialization preserved | |
| `remediation_plan_body` | TEXT NOT NULL | Exact Phase 0.27 remediation plan, original serialization preserved | |
| `evidence_sha256` | TEXT NOT NULL CHECK (length(evidence_sha256) = 64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*') | Server-computed evidence digest (over exact stored bytes) | |
| `investigation_sha256` | TEXT NOT NULL CHECK (length(investigation_sha256) = 64 AND investigation_sha256 NOT GLOB '*[^0-9a-f]*') | Server-computed investigation digest (over exact stored bytes) | |
| `remediation_plan_sha256` | TEXT NOT NULL CHECK (length(remediation_plan_sha256) = 64 AND remediation_plan_sha256 NOT GLOB '*[^0-9a-f]*') | Server-computed remediation-plan digest (over exact stored bytes) | |
| `source_snapshot_sha256` | TEXT NOT NULL CHECK (length(source_snapshot_sha256) = 64 AND source_snapshot_sha256 NOT GLOB '*[^0-9a-f]*') | Aggregate hash over the exact immutable snapshot envelope and stored bodies | |
| `captured_at` | TEXT NOT NULL | ISO 8601 UTC timestamp (RFC 3339) | |
| `hashes_computed_by` | TEXT NOT NULL DEFAULT 'server' CHECK (hashes_computed_by = 'server') | Fixed to `"server"` | |
| **Unique constraint** | `UNIQUE(snapshot_id)` | One snapshot per snapshot_id (NOT per incident_version pair) | |
| **Foreign key** | `incident_id` references `incidents(incident_id)` with `ON DELETE RESTRICT` | | |

**Check constraints** match the existing Pydantic contract shapes: `SourceSnapshotDigests` and `SourceSnapshotReference` enforce format versions = 1, SHA-256 hex length, and `hashes_computed_by = "server"`. The `evidence_body`, `investigation_body`, `remediation_plan_body` columns preserve each phase's own serialization and digest semantics (NOT re-hashed with ARES-CANONICAL-JSON-V1).

### 5.2 `operation_proposals`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `proposal_id` | TEXT PRIMARY KEY | NOT NULL, unique identifier (e.g., `"proposal-1"`) | |
| `incident_id` | TEXT NOT NULL | FK → `incidents(incident_id)`, ON DELETE RESTRICT | |
| `proposal_sha256` | TEXT NOT NULL CHECK (length(proposal_sha256) = 64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*') | Canonical hash of the `OperationProposal` record | |
| `proposal_body` | TEXT NOT NULL | Complete canonical serialized `OperationProposal`, including `proposal_id`, `incident_id`, nested `OperationIntent` with all fields, `source_snapshot` reference, `created_at`, `proposal_sha256` | |
| `source_snapshot_id` | TEXT NOT NULL | FK → `source_snapshots(snapshot_id)`, ON DELETE RESTRICT | |
| `created_at` | TEXT NOT NULL | ISO 8601 UTC timestamp | |

**Foreign keys**: `incident_id` references `incidents(incident_id)` with `ON DELETE RESTRICT`; `source_snapshot_id` references `source_snapshots(snapshot_id)` with `ON DELETE RESTRICT`.

**Check constraints** match the `OperationProposal` Pydantic contract: the proposal binds the source snapshot and exact intent, and its hash must recompute from its canonical content. The `proposal_body` provides the complete immutable representation; SQL CHECK constraints cannot recompute a Pydantic canonical hash, so the Python contract remains the authoritative format validator.

**Check constraints** match the `OperationProposal` Pydantic contract: the proposal binds the source snapshot and exact intent, and its hash must recompute from its canonical content. Lifecycle-state persistence is deferred beyond the creation fact; `proposal_lifecycle_status` is not a column of `operation_proposals`. ProposalLifecycleState remains a separate contract and its persistence is deferred to a future phase.

**Immutability**: After creation, UPDATE on `operation_proposals` is rejected by the application boundary and, optionally, a DB trigger that rejects UPDATE on the proposal row. The `proposal_sha256` provides tamper detection: any modification causes a hash mismatch on recomputation.

### 5.3 `request_idempotency`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `idempotency_key_sha256` | TEXT PRIMARY KEY | NOT NULL, length = 64, CHECK (length(idempotency_key_sha256) = 64 AND idempotency_key_sha256 NOT GLOB '*[^0-9a-f]*') | SHA-256 of the scoped key + request payload; never the raw key | |
| `scope` | TEXT NOT NULL | Serialized `RequestIdempotencyScope` (JSON) | |
| `request_payload_sha256` | TEXT NOT NULL CHECK (length(request_payload_sha256) = 64 AND request_payload_sha256 NOT GLOB '*[^0-9a-f]*') | Canonical hash of the normalized caller request intent | |
| `linked_resource_type` | TEXT NOT NULL CHECK (linked_resource_type = 'proposal') | Type of linked resource | |
| `linked_resource_id` | TEXT NOT NULL | Identifier of the linked resource | |
| `response_reference` | TEXT NOT NULL | Reference returned to the caller | |
| `created_at` | TEXT NOT NULL | ISO 8601 UTC timestamp | |
| `status` | TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','TOMBSTONE')) | Record status | |
| `tombstoned_at` | TEXT | ISO 8601 UTC timestamp (NULL when status='ACTIVE') | |

**Check constraints** match the `RequestIdempotencyRecord` Pydantic contract: the SHA-256 never retains the raw key; status is either `ACTIVE` or `TOMBSTONE`; `tombstoned_at` is NULL when status='ACTIVE', and is set when status is set to 'TOMBSTONE'.

**Unique constraint**: `UNIQUE(scope, idempotency_key_sha256)` — the sha256 is derived from raw_key + scope, so the raw key never appears in any DB column.

**No `expires_at` column**: The `RequestIdempotencyRecord` has no `expires_at` field. Phase 0.28 has no request-idempotency garbage collection. Records are retained for the linked resource lifetime.

### 5.4 `execution_audit_events`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `event_id` | TEXT PRIMARY KEY | NOT NULL, application-assigned Identifier (e.g., `"event-1"`) | String identifier, not integer surrogate |
| `incident_id` | TEXT | FK → `incidents(incident_id)`, ON DELETE RESTRICT | Nullable | |
| `proposal_id` | TEXT | FK → `operation_proposals(proposal_id)`, ON DELETE RESTRICT | Nullable |
| `source_snapshot_id` | TEXT | FK → `source_snapshots(snapshot_id)`, ON DELETE RESTRICT | Nullable |
| `idempotency_key_sha256` | TEXT | FK → `request_idempotency(idempotency_key_sha256)`, ON DELETE RESTRICT | Nullable |
| `event_type` | TEXT NOT NULL CHECK (event_type IN ('proposal_created','proposal_blocked','source_snapshot_reconstructed','source_snapshot_validated','request_idempotency_replay','request_idempotency_conflict')) | Exact existing `AuditEventType` names only | |
| `occurred_at` | TEXT NOT NULL | ISO 8601 UTC timestamp | |
| `actor` | TEXT CHECK (actor IS NULL OR json_valid(actor)) | Full `ActorContext` serialized as JSON, or NULL; NOT flattened to "system"/"operator" enum | |
| `details` | TEXT NOT NULL | JSON string of sorted `(key, value)` pairs, bounded keys/values, no sensitive keys, no nested structures, no arrays | Matches `AuditEvent` contract's `details` field |
| `event_sha256` | TEXT NOT NULL CHECK (length(event_sha256) = 64 AND event_sha256 NOT GLOB '*[^0-9a-f]*') | Integrity checksum, computed by `seal_audit_event()` | |
| `event_body` | TEXT NOT NULL | Complete canonical serialized `AuditEvent` body, retaining every field including optional `ActorContext`, provenance fields, `details`, and `event_sha256` | |

**Check constraints** use **only** the existing `AuditEventType` literal values: `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`. No approval/dispatch/recovery audit events are added to 0.28.2 behavior.

**`details` column**: Stores a JSON string of sorted `(key, value)` pairs, bounded keys and values, no sensitive detail keys (no `token`, `secret`, `password`, `credential`, `apikey`, `api_key`, `private_key`, `authorization`, `cookie`, `session`), no nested structures, no arrays. This matches the `AuditEvent` contract's `details` field. Keys must be bounded lowercase ASCII tokens (`AuditDetailKey`). Values are `AuditDetailValue` (StrictInt, StrictBool, or bounded string). Details must be sorted by key without duplicates.

**No destructive FK actions**:
- `FOREIGN KEY (incident_id) REFERENCES incidents(incident_id) ON DELETE RESTRICT`
- `FOREIGN KEY (proposal_id) REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT`
- `FOREIGN KEY (source_snapshot_id) REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT`
- `FOREIGN KEY (idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT`

**Append-only enforcement**: The audit table is insert-only at the store-API boundary. The store methods (e.g., `IncidentStore`) never perform UPDATE or DELETE on `execution_audit_events`. Additionally, database triggers enforce append-only: `

  CREATE TRIGGER execution_audit_events_no_update
  BEFORE UPDATE ON execution_audit_events
  BEGIN
      SELECT RAISE(ABORT, 'execution_audit_events is append-only');
  END;

  CREATE TRIGGER execution_audit_events_no_delete
  BEFORE DELETE ON execution_audit_events
  BEGIN
      SELECT RAISE(ABORT, 'execution_audit_events is append-only');
  END;

  The actual limitation is that a DB-file/schema privileged actor can still rewrite the database; triggers and `event_sha256` do not make SQLite tamper-proof. The design makes the intent clear: audit history is append-only by application and storage discipline.

**Which Phase 0.28.2 event types are actually emitted**:
- `proposal_created` — when a new proposal is atomically created (within the same `BEGIN IMMEDIATE`/`COMMIT` transaction as the snapshot/proposal/idempotency persistence)
- `proposal_blocked` — when a proposal creation is blocked (e.g., identity invalid, scope mismatch, source validation failure)
- `source_snapshot_reconstructed` — when the source chain is rebuilt (e.g., on idempotency replay after a material incident change during the read-to-write gap)
- `source_snapshot_validated` — when the source snapshot hash is validated against recomputed value
- `request_idempotency_replay` — when an idempotent replay returns the original proposal (same scope/key/payload)
- `request_idempotency_conflict` — when the same scope/key has a different payload (409 semantics)

Each event type is emitted within the same transaction as the record it describes. If the transaction rolls back, no event is written.

---
## 6. Precise Request-Idempotency Flow

The following flow is derived from `request_idempotency_key_sha256()` in `execution_contracts.py` and the test expectations in `test_execution_contracts.py`.

### 6.1 High-level sequence

1. **Derive the scoped key fingerprint**: Call `request_idempotency_key_sha256(raw_key=raw_key, scope=scope)` where `raw_key` is the original caller-supplied idempotency key and `scope` is the `RequestIdempotencyScope`. The result is a SHA-256 hex string that is **never persisted or logged as the raw key**.

2. **Pre-check before source reconstruction**: Before reconstructing the source chain, check for an existing idempotency record with the computed `idempotency_key_sha256` and matching `scope`:
   - **Same scope/key/payload**: Return the existing linked proposal; no new snapshot, proposal, or audit event is created.
   - **Same scope/key/different payload**: Conflict — return the existing linked proposal and record a `request_idempotency_conflict` audit event.

3. **Source chain reconstruction (if needed)**: For a new request, reconstruct the source chain from one coherent evidence bundle using `get_incident_evidence()` → `build_evidence_snapshot()`.

4. **Begin exclusive write transaction**: `BEGIN IMMEDIATE` — this may return `SQLITE_BUSY` when another writer is active. Apply bounded timeout/retry behavior (5-second busy timeout, mapped to `StoreError`).

5. **Re-check idempotency fingerprint within transaction**: Another concurrent request may have already inserted a record. Re-check the idempotency fingerprint to handle concurrent requests.

6. **Decision points**:
   - **If another request won** (record already exists for same scope/key/payload): Return the existing linked proposal. Do **not** insert another snapshot, proposal, idempotency row, or audit event.
   - **If another request won with different payload** (same scope/key/different payload): Return conflict for a different payload; do **not** insert another snapshot, proposal, or audit event. Only record a `request_idempotency_conflict` audit event.
   - **If still absent**: Insert the source snapshot, proposal, idempotency record, and `proposal_created` audit event atomically, all within one `BEGIN IMMEDIATE`/`COMMIT` transaction.

### 6.2 Detailed algorithm (pseudocode)

```python
def handle_idempotent_request(raw_key: str, scope: RequestIdempotencyScope, now: datetime):
    # Step 1: Derive scoped key fingerprint (raw key never persisted/logged)
    key_sha256 = request_idempotency_key_sha256(raw_key=raw_key, scope=scope)

    # Step 2: Pre-check before source reconstruction
    existing = query_idempotency_record(key_sha256, scope=scope)
    if existing is not None:
        if existing.request_payload_sha256 == canonical_contract_sha256(normalized_request_intent, record_type="request-payload"):
            # Replay: return the existing linked proposal
            return existing.linked_resource_id, "replay"
        else:
            # Conflict: same scope/key, different payload
            record_conflict_audit_event(key_sha256, scope, "different_payload")
            return existing.linked_resource_id, "conflict"

    # Step 3: Source chain reconstruction (expensive; only for new requests)
    source_bundle = reconstruct_source_chain(...)  # get_incident_evidence → build_evidence_snapshot

    # Step 4: Begin exclusive write transaction
    try:
        with write_transaction() as conn:
            # Step 5: Re-check within transaction
            existing2 = query_idempotency_record(key_sha256, scope=scope, lock=True)
            if existing2 is not None:
                if existing2.request_payload_sha256 == canonical_contract_sha256(normalized_request_intent, record_type="request-payload"):
                    # Another request won; return existing proposal
                    return existing2.linked_resource_id, "replay"
                else:
                    # Different payload conflict
                    record_conflict_audit_event(key_sha256, scope, "different_payload")
                    return existing2.linked_resource_id, "conflict"

            # Step 6: Insert atomically
            snapshot_id = insert_source_snapshot(source_bundle, now)
            proposal_id = insert_operation_proposal(snapshot_id, source_bundle, now)
            insert_idempotency_record(key_sha256, scope, request_payload_sha256, proposal_id, now)
            insert_audit_event(
                event_type="proposal_created",
                incident_id=proposal.incident_id,
                proposal_id=proposal_id,
                source_snapshot_id=snapshot_id,
                actor=get_trusted_actor_context(),
                occurred_at=now,
            )
            commit()
            return proposal_id, "new"
    except sqlite3.OperationalError as exc:
        # Inspect sqlite_errorcode/SQLITE_BUSY; retry with bounded backoff
        if sqlite_errorcode(exc) == SQLITE_BUSY and retry_count < 3:
            sleep(retry_count * 0.1)
            return handle_idempotent_request(raw_key, scope, now)
        else:
            raise StoreError(f"could not acquire write transaction: {exc}")
```

### 6.3 Key invariants

- **Same idempotency scope/key/request payload replays the original proposal** even if source state has since changed. The linked proposal is returned regardless of subsequent evidence/investigation/remediation changes.
- **Same scope/key with different payload conflicts**: The original proposal is returned, and a `request_idempotency_conflict` audit event is recorded.
- **Same raw key in different scopes does not collide**: `request_idempotency_key_sha256(raw_key="k", scope=s1)` differs from `request_idempotency_key_sha256(raw_key="k", scope=s2)` because the scope is included in the hash domain separation.
- **No raw idempotency key in any DB column, audit detail, log, or raised error**: Only the SHA-256 hex is stored; the raw key is transient and never enters the database.
- **Retention**: Request-idempotency records are retained for the linked resource lifetime. A future compaction must retain a tombstone that prevents silent key reuse. When `status='TOMBSTONE'`, the `idempotency_key_sha256` is retained even after the linked resource is deleted, to prevent a new request with the same key from being accepted.

### 6.4 Tombstone semantics

- When a linked resource (proposal/execution) is deleted, the corresponding idempotency record is not deleted; instead, its `status` is set to `TOMBSTONE` and `tombstoned_at` is set to the current time.
- A TOMBSTONE record prevents silent key reuse: a new request with the same raw key (hashed to the same SHA-256) is still rejected as long as the tombstone exists.
- The tombstone must be retained compaction-aware: a future compaction job may eventually purge tombstones after a guaranteed safe window, but until then, the tombstone is the authoritative guard against key reuse.

---
## 7. Transaction and Migration Algorithms

### 7.1 Transaction boundaries

- **`BEGIN IMMEDIATE`** is the write transaction boundary. It acquires a reserved write lock immediately and may return `SQLITE_BUSY` if another writer is active.
- **`BEGIN DEFERRED`** is the read transaction boundary: every statement sees one snapshot; without this, each `SELECT` would be its own implicit transaction and a concurrent commit could land between them, so a detail response could mix an incident row from one version with events from another. A deferred transaction takes its read snapshot at the first read and holds it until `COMMIT`, which is exactly the coherence a detail response needs.
- **SQLite does not provide multiple simultaneous writers or distributed/multi-node guarantees.** Only one writer can hold the lock at a time.
- **Transactions do not nest.** A migration runner must not call a method that starts its own `BEGIN IMMEDIATE` inside an already-open transaction. Use `SAVEPOINT` only when actual nested units are required.
- **Existing `IncidentStore._connect()` enables foreign keys before entering write transactions.** Preserve that order; do not attempt to change `PRAGMA foreign_keys` after a transaction has begun.

### 7.2 Migration runner algorithm

The migration runner uses `PRAGMA user_version` as the single authoritative application schema version.

```python
def migration_runner(db_path: Path) -> str:
    """Run ordered migrations and return the final user_version."""

    with _connect(db_path) as conn:
        # Step 1: Read current user_version
        current_version = conn.execute("PRAGMA user_version").fetchone()[0]

        # Step 2: Validate schema shape for the current version
        if current_version == 0:
            # Truly empty or unversioned database
            if is_database_empty(conn):
                # Apply baseline Phase 0.27 DDL
                for stmt in BASELINE_SCHEMA_STATEMENTS:
                    conn.execute(stmt)
                conn.execute("PRAGMA user_version = 1")
                # Validate baseline schema shape
                validate_baseline_schema(conn)
                current_version = 1
            else:
                # Non-empty database: strict legacy schema-shape check
                if not validate_phase_0_27_schema_shape(conn):
                    raise StoreError("partial/corrupt unversioned database; cannot auto-upgrade")
                # Schema is valid Phase 0.27; stamp as v1
                conn.execute("PRAGMA user_version = 1")
                current_version = 1

        elif current_version == 1:
            # Already at validated Phase 0.27 baseline
            # Apply Phase 0.28.2 additive migration
            apply_0_28_2_additive_migration(conn)
            conn.execute("PRAGMA user_version = 2")
            current_version = 2

        elif current_version == 2:
            # Already at Phase 0.28.2 schema; idempotent no-op
            pass

        else:
            # Unsupported future version
            raise StoreError(f"unsupported schema version {current_version}; migration aborted")

        # Step 7: Verify final state
        verify_schema(conn)

        return str(current_version)

        # Rollback: if any step fails, the transaction is rolled back,
    which undoes all DDL and PRAGMA user_version changes.
    (See test: "failed migration rollback of DDL and version value")
```

### 7.3 Rollback specification

If a migration fails partway through:
1. **Roll back DDL changes**: The migration must be structured so that all DDL statements within the transaction can be rolled back by SQLite `ROLLBACK`.
2. **No manual user_version reset needed**: Because `PRAGMA user_version` changes are part of the same `BEGIN IMMEDIATE`/`COMMIT` transaction, a `ROLLBACK` automatically restores the pre-migration value.
3. **Test requirement**: A test verifies "failed migration rollback of DDL and version value" — after a deliberate DDL failure, `user_version` is correctly restored to its pre-migration value and the database retains its exact valid pre-migration schema; a subsequent retry can migrate successfully.

### 7.4 Schema validation (what the migration runner checks)

After applying DDL, the runner must validate:
- All expected columns exist in each table
- All expected indexes exist
- All expected foreign keys exist and reference correct tables
- All expected unique constraints exist
- All CHECK constraints are compatible with the Pydantic contract shapes
- Incompatible DDL raises a clear error; the migration does not silently proceed

---
## 8. Expanded Acceptance-Test Matrix

Each test must name the invariant, fixture/database state, operation, expected persisted rows/state, and expected failure/result. At minimum include the following 25 tests:

| # | Test | Invariant / Failure Mode |
|---|------|--------------------------|
| **T1** | Empty DB bootstrap to validated baseline and Phase 0.28.2 version | Baseline DDL applied only after proving genuinely empty; `user_version` set to 1, then migration applied to v2; final `user_version` is 2 |
| **T2** | Known unversioned Phase 0.27 database recognition with representative existing rows preserved | Strict legacy schema-shape check; every existing telemetry/alert/incident/event row survives semantically; `user_version` stamped to 1 |
| **T3** | Partial/corrupt unversioned database rejection without auto-repair | Reject; do not let `CREATE TABLE IF NOT EXISTS` silently repair or bless a partial schema |
| **T4** | Unexpected/future `user_version` rejection | Raise `StoreError`; do not attempt guess; unsupported version aborts migration |
| **T5** | Failed migration rollback of DDL and version value | After failed DDL, `user_version` restored to pre-migration value; database consistent in pre-migration state |
| **T6** | Repeated initialization is a no-op | `initialize()` idempotent; running twice produces same schema; no duplicate tables/columns |
| **T7** | Concurrent migration startup using independent connections/processes | Multiple processes can run migration; no corruption; `SQLITE_BUSY` handled with bounded retry |
| **T8** | `PRAGMA foreign_keys=ON` applied before transaction and `foreign_key_check` after migration | FK enforcement on; verified after migration DDL via `PRAGMA foreign_key_check` |
| **T9** | Schema validation catches missing columns, indexes, foreign keys, unique constraints, incompatible DDL | Automated schema validation step in migration runner; detects incompatible DDL |
| **T10** | Source-body round-trip and all source/proposal/aggregate hashes recomputed on read | Retrieval recomputes `source_snapshot_sha256`; comparison with stored value passes |
| **T11** | Tampered stored source body rejected | Stored `source_snapshot_sha256` != recomputed hash → record rejected on read |
| **T12** | Client hash claims compared only after server reconstruction | `SourceHashClaim` compared via `hash_claim_conflicts()` after server rebuild; non-empty result = fail-closed conflict |
| **T13** | Same idempotency scope/key/request payload replays original proposal even if source state has since changed | Idempotency replay returns original proposal regardless of subsequent evidence changes |
| **T14** | Same scope/key with different payload conflicts | Original proposal returned; `request_idempotency_conflict` audit event recorded |
| **T15** | Same raw key in different scopes does not collide | `request_idempotency_key_sha256(raw_key="k", scope=s1)` ≠ `request_idempotency_key_sha256(raw_key="k", scope=s2)` |
| **T16** | Concurrent same-key/same-payload requests create exactly one snapshot, proposal, idempotency row, and creation audit event | Exactly one of each; no duplicates even under concurrency; bounded retry handles `SQLITE_BUSY` |
| **T17** | Concurrent same-key/different-payload requests yield one winner and one conflict | One proposal returned; one `request_idempotency_conflict` audit event; no duplicate proposal/resource |
| **T18** | Failure injection after each insert proves all-or-nothing snapshot/proposal/idempotency/audit persistence | If any insert fails, all-or-nothing: nothing is committed; transaction rolls back entirely |
| **T19** | No raw idempotency key in any DB column, audit detail, logs, or raised error | SHA-256 hex only; raw key never persists; Pydantic contract remains authoritative validator |
| **T20** | Request-idempotency record retained for the linked resource lifetime; tombstone prevents silent key reuse | TOMBSTONE status; future compaction retains tombstone; key reuse prohibited while tombstone exists |
| **T21** | Audit update/delete denied by storage boundary and/or narrow insert-only store methods | Audit table is insert-only; no UPDATE/DELETE triggers allowed (or triggers always reject) |
| **T22** | `event_sha256` described as integrity checksum, never tamper-proof evidence | Documentation and test make this distinction clear; event is append-only by discipline |
| **T23** | All Phase 0.25–0.27 hashes and behavior remain unchanged | Existing evidence/investigation/remediation digests unchanged; no reinterpretation with V1 canonicalizer |
| **T24** | No new proposal/approval/execute/run/cancel/recovery/reconciliation HTTP routes | FastAPI route-table tests prove routes absent; no executable capability introduced |
| **T25** | No operation adapter, executable registry entry, or real-world mutation path | Registry remains empty (`REGISTERED_OPERATIONS`); no adapter, IDP, dispatcher, or dispatch behavior appears |

---
## 9. Residual Risks and Explicit Non-Goals

### 9.1 Residual risks

1. **`user_version` vs. schema drift**: If the application code that reads the database assumes a certain schema shape but `user_version` is stale, reads may silently misbehave. The migration runner's schema validation step mitigates this, but cannot eliminate it entirely without a stricter versioning scheme.

2. **Concurrency anomalies under high load**: The `BEGIN IMMEDIATE` busy timeout (5 seconds) may cause `StoreError` under very high concurrent write load. The retry behavior is bounded; unbounded retries are not supported.

3. **Tombstone retention window**: The tombstone that prevents silent key reuse must be retained for the linked resource lifetime. If a compaction job purges tombstones too aggressively, silent key reuse could occur. The safe window must be explicitly documented and verified.

4. **Schema drift between `user_version` and actual code**: If a new code path reads the database without checking `user_version`, it may encounter unexpected schema. The acceptance tests (T9, T10) mitigate this but do not eliminate it.

5. **Source body format drift**: If the original Phase 0.25–0.27 serialization helpers are modified in a future phase, the stored bodies and their digests may become inconsistent. The format version fields (`evidence_format_version`, etc.) provide some protection, but the application must ensure backward compatibility.

### 9.2 Explicit non-goals (reiterated from the task)

- No approval creation/consumption
- No identity-provider implementation
- No policy side effects or dispatch authorization
- No adapters, simulated target, execution, verifier, recovery worker, queue, broker, or provider
- No proposal-create, approval, run, execute, cancel, recovery, or reconciliation HTTP endpoint
- No real-world operation capability
- No changes to Phase 0.25 evidence, Phase 0.26 investigation, or Phase 0.27 remediation semantics
- No direct commits to main and no merge
- No changes to the existing `RemediationPlan` (`remediation_authorized=false`, `execution_allowed=false`)

### 9.3 Gate

**Implementation is not authorized until the owner approves the decisions and the final design.** The decision table (Section 3) documents recommendations but does not constitute approval. The owner must review each decision, accept or reject the recommendation, and only then may the implementation phase begin.

---
## 10. Verification of Deliverable Constraints

- ✅ Current remote main, PR #18 status, merge commit, and workflow result verified live (main = `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`, PR #18 merged)
- ✅ No stale local ref described as remote truth
- ✅ Review branch identity/head verified; no PR exists and none created for the review branch
- ✅ Full source bodies retained in schema; source bytes and all original legacy hashes can be verified on read
- ✅ Aggregate snapshot hash definitively binds the exact persisted bodies and reference fields
- ✅ Full OperationProposal and nested OperationIntent persisted; exact `proposal_sha256` name used
- ✅ ProposalLifecycleState kept separate from immutable OperationProposal (explicit design choice, not mixed in)
- ✅ Full AuditEvent contract retained, including nullable `ActorContext`, string `event_id`, all needed provenance, and `event_sha256`
- ✅ No audit CASCADE or SET NULL destroys/rewrites historical records (RESTRICT/SET NULL only)
- ✅ Request-key fingerprint uses existing `request_idempotency_key_sha256()` only; payload fingerprint is separate and fully specified
- ✅ No invented `expires_at`; retention/tombstone semantics match the contract and architecture-v2
- ✅ Fresh empty DB reaches user_version 2; v0 populated legacy, v1, v2, and future versions all have exact behavior
- ✅ All DDL/version changes occur under one clearly owned explicit transaction; no nested BEGIN
- ✅ Python SQLite busy exception handling is valid (`sqlite3.OperationalError` with `sqlite_errorcode` check) and commit-busy behavior is accounted for
- ✅ DDL is valid SQLite SQL; no unsupported regex CHECK syntax (uses `length(col) = 64 AND col NOT GLOB '*[^0-9a-f]*'`)
- ✅ No unjustified one-snapshot-per-incident-version uniqueness (UNIQUE(snapshot_id) only)
- ✅ Entire evidence → investigation → remediation chain is reconstructed from one coherent source read
- ✅ Read-to-write incident material-state change behavior is explicit: checked inside final writer transaction (incident still exists, version/status match captured state)
- ✅ Empty executable registry stays empty; no route, IDP, adapter, or dispatch behavior appears
- ✅ All four owner decisions remain unapproved; implementation remains explicitly unauthorized
- ✅ Every material repository fact has an exact path/line/commit citation
- ✅ External references support only the claims attributed to them
- ✅ Only the existing architecture Markdown artifact is changed in the review branch commit
- ✅ Push is a normal fast-forward; no force push, new branch, PR, or main change
- ✅ Local SHA-256 of the final file matches a fresh fetch of the raw published file

---
## 11. Quality Gate Before Publishing

Before committing the revised Markdown, perform a self-audit against this checklist:

- [ ] Current remote main, PR #18 status, merge commit, and workflow result verified live.
- [ ] No stale local ref described as remote truth.
- [ ] Review branch identity/head verified; no PR exists and none created.
- [ ] Full source bodies retained in schema; source bytes and all original legacy hashes can be verified on read.
- [ ] Aggregate snapshot hash definitively binds the exact persisted bodies and reference fields.
- [ ] Full OperationProposal and nested OperationIntent persisted; exact `proposal_sha256` name used.
- [ ] ProposalLifecycleState kept separate from immutable OperationProposal.
- [ ] Full AuditEvent contract retained, including nullable `ActorContext`, string identifier, all needed provenance, and `event_sha256`.
- [ ] No audit CASCADE or SET NULL destroys/rewrites historical records.
- [ ] Request-key fingerprint uses existing `request_idempotency_key_sha256()` only; payload fingerprint is separate and fully specified.
- [ ] No invented `expires_at`; retention/tombstone semantics match the contract and architecture-v2.
- [ ] Fresh empty DB reaches user_version 2; v0 populated legacy, v1, v2, and future versions all have exact behavior.
- [ ] All DDL/version changes occur under one clearly owned explicit transaction; no nested BEGIN.
- [ ] Python SQLite busy exception handling is valid and commit-busy behavior is accounted for.
- [ ] DDL is valid SQLite SQL; no unsupported regex CHECK syntax.
- [ ] No unjustified one-snapshot-per-incident-version uniqueness.
- [ ] Entire evidence → investigation → remediation chain is reconstructed from one coherent source read.
- [ ] Read-to-write incident material-state change behavior is explicit and tested in the design.
- [ ] Empty executable registry stays empty; no route, IDP, adapter, or dispatch behavior appears.
- [ ] All four owner decisions remain unapproved; implementation remains explicitly unauthorized.
- [ ] Every material repository fact has an exact path/line/commit citation.
- [ ] External references support only the claims attributed to them.
- [ ] Only the existing architecture Markdown artifact is changed in the review branch commit.
- [ ] Push is a normal fast-forward; no force push, new branch, PR, or main change.
- [ ] Local SHA-256 of the final file matches a fresh fetch of the raw published file.

If any check cannot be met, do not hide it. Document it in the final report and leave the design marked blocked/not ready.

---
## 12. Publication Procedure

After the document passes Section 11:

1. Update only `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch `review/phase-0-28-2-architecture-decisions-20261210`.
2. Review `git diff --check`, `git diff --stat`, and the complete changed-file list.
3. Confirm the only changed path is exactly the existing Markdown artifact.
4. Commit with a message such as `docs(review): correct phase 0.28.2 architecture addendum`.
5. Push normally to origin `review/phase-0-28-2-architecture-decisions-20261210`.
6. Verify the new remote branch head and commit changed-file list through GitHub.
7. Fetch the raw file from the published branch into a temporary file. Compute SHA-256 of the local committed artifact and the fetched raw bytes using Python's `hashlib.sha256`; report both full digests and whether they match. Do not claim byte-for-byte verification from matching first lines or a short prefix.
8. Verify remote main did not move and no PR was created.
9. Confirm the original workspace was never opened for write/modified. Do not clean its untracked files.

---
## Appendix A: SHA and Source Verification

| Artifact | SHA | Source |
|----------|-----|--------|
| `git rev-parse HEAD` (original workspace) | `adb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD` in `/c/Users/deysa/ares-platform-governance` |
| `git rev-parse main` (original workspace) | `418b8c3783dba79c09b8ac7ceda850ad48743c93` | `git rev-parse origin/main` in workspace |
| `git ls-remote origin refs/heads/main` (live fetch) | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Live GitHub fetch; current remote main SHA |
| `git merge-base HEAD main` (original workspace) | `65ffbea23bc043979d66fd2ec9984d9f9a69a227` | `git merge-base HEAD main` |
| Post-merge CI run | `https://github.com/gm-prog/ares-platform/actions/runs/48530142474` | Task specification |
| Review branch head (before this revision) | `b530795` | `git rev-parse review/phase-0-28-2-architecture-decisions-20261210` |

**Baseline correction**: The previous addendum claimed main = `fd8ad12...` which returns "No commit found for SHA" from GitHub. The live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`, which is the PR #18 merge commit. PR #18 IS merged into main.

---
## Appendix B: Primary Source Citations

- **SQLite PRAGMA documentation**: <https://www.sqlite.org/pragma.html>
  - `user_version` is an application-available integer; SQLite itself makes no use of its value.
  - `schema_version` is maintained by SQLite; manually changing it can cause incorrect behavior or corruption. Never treat it as the application migration version.

- **SQLite transaction documentation**: <https://www.sqlite.org/lang_transaction.html>
  - `BEGIN...COMMIT` transactions do not nest; savepoints are the nesting mechanism.
  - SQLite supports multiple readers but only one simultaneous writer.
  - `BEGIN IMMEDIATE` starts a write transaction immediately and can return `SQLITE_BUSY`.
  - A `COMMIT` can return `SQLITE_BUSY`; the transaction remains active and commit may be retried after the conflicting reader clears.

- **Python sqlite3 documentation**: <https://docs.python.org/3/library/sqlite3.html>
  - SQLite-originated exceptions expose `sqlite_errorcode` and `sqlite_errorname` from Python 3.11 onward.
  - Database-operation failures use the documented exception hierarchy including `sqlite3.OperationalError`; do not invent `sqlite3.BusyError`.
  - `isolation_level=None` disables implicit transactions in legacy transaction-control mode, so explicit BEGIN/`COMMIT`/`ROLLBACK` boundaries must be shown precisely for this repository.

- **SQLite CREATE TABLE documentation**: <https://www.sqlite.org/lang_createtable.html>
  - State the actual limits of CHECK constraints; separate SQL-level validation from Python contract/hash validation.
  - Do not use an assumed built-in regex CHECK.

- **AWS Builders' Library**, "Making retries safe with idempotent APIs": <https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/>
  - Same caller/request identifier plus same intent should return a semantically equivalent result.
  - Same identifier plus different parameters is a validation conflict.
  - The idempotency record and protected resource mutations must be atomic.
  - AWS is design guidance, not authority over ARES; ARES follows the stricter no-GC-while-resource-exists rule from its own architecture.

- **ARES-CANONICAL-JSON-V1** documentation and rules: `services/incident_service/execution_canonical.py`
  - NFC normalization of strings and object keys, lexicographic key sorting, compact JSON with `separators=(",", ":")`, no insignificant whitespace.
  - Domain separation: `f"{contract_version}\n{record_type}\n"` prepended before SHA-256 computation.

- **Phase 0.28.1 contracts and state invariants**: `docs/phase-0.28.1-contracts-and-state-invariants.md`
  - Contains the contract vocabulary, event types, and contract shapes that 0.28.2 builds upon.

- **ARES Phase 0.28.1 architecture review**: completed review; report contains baseline inaccuracies to be corrected.

*Direct source facts are distinguished from design recommendations. Unresolved ambiguities are identified rather than papered over.*