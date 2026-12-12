# ARES Phase 0.28.2 — Architecture Decision Addendum (Revised)



*Design-only documentation task. No product code, product tests, runtime migrations, or database DDL were implemented or executed. This document is a design deliverable only. **Phase 0.28.2 implementation is NOT AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION.** The four owner decisions in the Owner Decision Register below are now **OWNER-APPROVED — RECORDED (Option A each)**; recording them does not authorize Phase 0.28.2 implementation. A review branch, commits, and pushes were created as part of the documentation publication process.*



---

## Owner Decision Register — Owner Decisions Recorded; Implementation Not Authorized



This register is the single authoritative inventory of the four owner decisions. The recommendations below were the document author's recommendations only; the owner has now explicitly selected **Option A for each of OD-1 through OD-4**, as recorded in the Status column and the paragraph following the table. No approval was inferred from existing code, a published document, a review comment, a commit, or a prior recommendation. Recording these decisions does not authorize implementation (see the implementation gate below).



| ID | Decision requiring owner approval | Recommendation (non-binding until approved) | Consequence of the alternative | Status |

|---|---|---|---|---|

| OD-1 | Use PRAGMA user_version as the sole schema-version authority (whether a migration ledger exists is decided separately under OD-4). | Adopt `PRAGMA user_version` as the sole authority (Sections 3.8/7.2), with exact schema-shape validation as the guard against drift. | Alternative: introduce a migration-ledger table recording applied versions. That adds a second source of truth that can disagree with the schema actually present, and would require its own consistency/migration rules. | **OWNER-APPROVED — RECORDED (Option A)** |

| OD-2 | Use a trusted internal ActorContext; never trust client-supplied actor identity; do not include a production identity-provider implementation in this phase. | Accept `actor` only as a server-side trusted internal `ActorContext` (Section 6.0); no production IdP in Phase 0.28.2. | Alternative: trust client-supplied identity, or build a production IdP now. Trusting client identity would let a caller impersonate any actor and defeat idempotency scoping; building a production IdP expands Phase 0.28.2 well beyond its stated scope. | **OWNER-APPROVED — RECORDED (Option A)** |

| OD-3 | Do not add a public HTTP proposal-creation endpoint in Phase 0.28.2. | Keep proposal creation internal-only (no route) in this phase (Sections 6, 9.2). | Alternative: expose a public HTTP proposal-creation endpoint now. That would require authentication/transport/authorization design that this phase explicitly defers, and would widen the attack surface before OD-2's unresolved trusted-context producer, production `test_identity` rejection, and trusted-clock/expiry safeguards are separately designed and authorized (OD-2 is approved; those safeguards remain unimplemented). | **OWNER-APPROVED — RECORDED (Option A)** |

| OD-4 | Do not add a separate migration-ledger table. | Do not add a separate migration-ledger table; version authority is `PRAGMA user_version` per OD-1. | Alternative: add a migration-ledger table. It overlaps OD-1 but is a separately listed owner decision: a ledger table would need its own bootstrap, integrity, and reconciliation rules against `user_version` and actual schema shape. | **OWNER-APPROVED — RECORDED (Option A)** |



OD-1 and OD-4 are listed as separate rows because they are separately recorded owner decisions in this project, even though they overlap conceptually; neither row's status implies the other's. **Recorded owner decisions (Option A each): OD-1** — `PRAGMA user_version` is the sole schema-version authority, guarded by exact schema-shape validation (rationale: one authoritative source; avoid competing state; fail closed on unsupported versions and partial, corrupt, or mismatched schemas; shape validation is not database-file tamper protection; OD-1 does not determine OD-4). **OD-2** — trusted, server-side internal `ActorContext` only; no production IdP in this phase; B rejected, C not selected; client identity is never trusted; `ActorContext` is data, not authentication proof; the coordinator may consume `actor.actor_id` for idempotency and audit attribution but must not authenticate callers or derive trusted identity from client input; missing trusted context fails closed; still unresolved and unimplemented: production context producer, production rejection of `test_identity`, trusted `ExecutionClock` wiring and expiry enforcement; Option C would require separate architecture/security design and explicit authorization. **OD-3** — proposal creation remains internal-only; no public HTTP proposal-creation endpoint; B rejected; any future endpoint requires separate security/architecture design, including OD-2's unresolved trusted-context producer, production `test_identity` rejection, and trusted-clock/expiry safeguards, and explicit authorization; this decision does not secure, modify, or certify existing routes, and deployment controls remain unverified. **OD-4** — no separate migration-ledger table; B-authoritative and B-audit-only rejected; `user_version` remains the sole schema-version authority; preserve transactional migrations, exact shape validation, and fail-closed handling; no migration decision may depend on a ledger; this does not remove or redefine operational audit events. The recorded OD-1(A) + OD-4(A) pairing is coherent: no ledger and no competing authority, so no competing-authority precedence rule is needed. **All four decisions are OWNER-APPROVED — RECORDED (Option A each). Phase 0.28.2 implementation is NOT AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION.** Recording these decisions does not authorize implementation, and the unresolved safeguards above remain unimplemented.



---

## 1. Corrected Live Baseline and Publication State



| Item | Value | Source |

|------|-------|--------|

| **Remote main SHA** (verified `git ls-remote origin refs/heads/main`) | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Live GitHub fetch, December 2026 |

| **PR #18 merged status** | **Merged** into main at `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | GitHub PR #18 metadata; merge commit on main |

| **PR #18 head SHA** | `aadb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD` in original workspace; confirmed via GitHub PR #18 metadata |

| **PR #18 merge commit SHA** | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Merge commit on main; `git merge-base --is-ancestor adb417... main` confirms descent |

| **Post-merge CI run 48530142474** | Conclusion: success; all jobs passed (lint-and-test, hook-governance-windows, build-containers) | GitHub Actions run metadata |

| **Current main on original workspace** | `418b8c3783dba79c09b8ac7ceda850ad48743c93` (Phase 0.27 merge, stale local ref; live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`) | `git rev-parse origin/main` in original workspace — stale local ref, not current remote main |

| **Branch relationship (Round 3.1 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `958573399f81ed4ca95f2a5f99471950d3f97af1`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210` at preflight. `git rev-list --left-right --count origin/main...HEAD` → `0 10` (0 behind, 10 ahead of main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`; the counts print behind first, ahead second). Exactly one tracked path differs from main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. | `git fetch origin`, `git rev-parse`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only origin/main...HEAD` |

| **Branch relationship (Round 3.2 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `927d4cfd6121d2dd3b57b2c5da123b48eee57d2e`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210`. `git rev-list --left-right --count origin/main...HEAD` → `0 11` (0 behind, 11 ahead of pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`). Exactly one tracked path differs from pinned main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is unmodified, MD5 `BA8B12F798D370E74532379247E80518`. | `git fetch origin`, `git status --short --branch`, `git rev-parse HEAD`, `git rev-parse origin/review/...`, `git rev-parse origin/main`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only 37e4dbd...HEAD`, `md5sum` |

| **Branch relationship (Round 3.3 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `016f263ceaa2abb7ef3c77cd845975d9864a2972`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210`. `git rev-list --left-right --count origin/main...HEAD` → `0 12` (0 behind, 12 ahead of pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`). Exactly one tracked path differs from pinned main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is unmodified, MD5 `BA8B12F798D370E74532379247E80518`. | `git fetch origin`, `git status --short --branch`, `git rev-parse HEAD`, `git rev-parse origin/review/...`, `git rev-parse origin/main`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only 37e4dbd...HEAD`, `md5sum` |

| **Branch relationship (Round 3.4 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `dc3855a6a9475679756a21fd74dee698b9a4e686`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210`. `git rev-list --left-right --count origin/main...HEAD` → `0 13` (0 behind, 13 ahead of pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`). Exactly one tracked path differs from pinned main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is unmodified, MD5 `BA8B12F798D370E74532379247E80518`. | `git fetch origin`, `git status --short --branch`, `git rev-parse HEAD`, `git rev-parse origin/review/...`, `git rev-parse origin/main`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only 37e4dbd...HEAD`, `md5sum` |

| **Branch relationship (Round 3.5 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `49da52aaecf9baa2a6c4c1f23d987f5ea6b5b664`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210` at preflight. `git rev-list --left-right --count origin/main...HEAD` → `0 14` (0 behind, 14 ahead of pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`). Exactly one tracked path differs from pinned main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is unmodified, MD5 `BA8B12F798D370E74532379247E80518` (recorded before editing; equality re-verified after publication). This Round 3.5 document does not embed the hash of the commit that introduces it; that hash is reported in the accompanying final report. | `git status --short --branch`, `git rev-parse HEAD`, `git rev-parse origin/review/...`, `git rev-parse origin/main`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only 37e4dbd...HEAD`, `md5sum` |

| **Branch relationship (Round 3.6 verified starting baseline)** | Review branch `review/phase-0-28-2-architecture-decisions-20261210`; starting HEAD `65312cd576201da7749e86b57b860ab92e115055`, equal to `origin/review/phase-0-28-2-architecture-decisions-20261210` at preflight. `git rev-list --left-right --count origin/main...HEAD` → `0 15` (0 behind, 15 ahead of pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`). Exactly one tracked path differs from pinned main: `review-artifacts/phase-0.28.2-architecture-decisions.md`. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is unmodified, MD5 `BA8B12F798D370E74532379247E80518` (recorded before editing; equality re-verified after publication). This Round 3.6 document does not embed the hash of the commit that introduces it; that hash is reported in the accompanying final report. | `git status --short --branch`, `git rev-parse HEAD`, `git rev-parse origin/review/...`, `git rev-parse origin/main`, `git rev-list --left-right --count origin/main...HEAD`, `git diff --name-only 37e4dbd...HEAD`, `md5sum` |

| **No PR created for review branch** | The branch itself is the review handoff; no pull request was opened | GitHub API verification |



**Round 3.1 scope (authorized artifact set)**: This revision is the Round 3.1 Adversarial Closure Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and reconciles exactly three targeted defects — **R3.1-A** (SQLite runtime compatibility without raising the project minimum), **R3.1-B** (binding the persisted replay record to the expected request scope), and **R3.1-C** (re-checking the incident FK parent inside the blocked-event transaction). Section 3.11 records the dispositions; the normative corrections are in Section 3.8, Section 6.2/6.3, and Section 7.4/7.5/7.6. Round 3.1 does not reopen the completed R3-A through R3-F work, does not change `requires-python`, does not adopt a project-wide SQLite minimum, and adds no API, schema object, URI format, dependency, or owner decision. The pre-existing untracked `docs/phase-0.28.2-architecture-decisions.md` is a user file that stays untouched; its MD5 is `BA8B12F798D370E74532379247E80518` before and after this revision. The documentation commit created by this revision is reported with its SHA in the accompanying final report rather than embedded here, because a document cannot contain the hash of the commit that introduces it.

**Round 3.2 scope (authorized artifact set)**: This revision is the Round 3.2 Consistency Remediation Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and reconciles exactly four targeted defects — **R3.2-A** (the idempotency SQL column/contract mapping), **R3.2-B** (the two index-inspection paths), **R3.2-C** (binding the validated proposal to the expected incident scope), and **R3.2-D** (helper/type contracts required by the compatibility pseudocode). Section 3.12 records the dispositions; the normative corrections are in Section 5.3, Section 6.2/6.3/6.4/6.5, and Section 7.5/7.6. Round 3.2 does not reopen R3-A through R3-F or R3.1-A through R3.1-C, does not change `requires-python`, does not adopt a project-wide SQLite minimum, and adds no API, schema object, URI format, dependency, or owner decision. No database was opened, no DDL was executed, and no product test was run.



**Round 3.3 scope (authorized artifact set)**: This revision is the Round 3.3 Integrity Closure Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and closes exactly two targeted defects — **R3.3-A** (the persisted idempotency payload hash is not bound to the exact intent inside its linked, validated proposal) and **R3.3-B** (persisted source-snapshot retrieval does not validate every stored body-hash/format-version projection and does not re-run the original Phase 0.25–0.27 digest validation against the stored bodies). Section 3.13 records the dispositions; the normative corrections are in Section 4.2/4.3, Section 5.1/5.2/5.3, and Section 6.1/6.3/6.4/6.5, with the Section 8 future-test matrix, the Section 9/10/11 statements, and Appendix B updated to match. Round 3.3 does not reopen R3-A through R3-F, R3.1-A through R3.1-C, or R3.2-A through R3.2-D; it does not change `requires-python`, does not adopt a project-wide SQLite minimum, and adds no API, route, table, column, event literal, dependency, serialization version, or owner decision. No database was opened, no DDL was executed, and no product test was run.

**Round 3.4 scope (authorized artifact set)**: This revision is the Round 3.4 Source-Body Identity Binding Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and closes exactly one targeted defect — **R3.4-A**: Round 3.3 proved that each stored source body is internally valid and that the proposal reference matches its row, but never required the validated Phase 0.25 evidence, Phase 0.26 investigation, and Phase 0.27 remediation-plan bodies to describe the same incident identity and captured metadata as the persisted `source_snapshots` row. Section 3.14 records the disposition; the normative corrections are in Section 4.2/4.3, Section 5.1/5.2/5.3, and Section 6.1/6.2/6.3/6.4/6.5, with the Section 8 future-test matrix, the Section 9/10/11 statements, and Appendix B updated to match. Round 3.4 does not reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, or R3.3-B; it does not change `requires-python`, does not adopt a project-wide SQLite minimum, and adds no API, route, table, column, event literal, dependency, serialization version, or owner decision. No database was opened, no DDL was executed, and no product test was run.

**Round 3.5 scope (authorized artifact set)**: This revision is the Round 3.5 Format-Version Test Feasibility Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and corrects the future-test feasibility of **R3.4-A7 and R3.4-A8 only**, by distinguishing normal Pydantic validation, database DDL enforcement, and direct defensive-validator testing of `validate_source_body_bindings()`. Section 3.15 records the disposition; the normative stage-D design in Section 4.3 and the replay algorithm in Section 6.3 are unchanged. Round 3.5 does not reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, or R3.4-A's semantic body-to-snapshot binding; it adds no API, route, table, column, event literal, dependency, serialization version, format version, or owner decision, and changes no product behavior. No database was opened, no DDL was executed, and no product test was run; the corrected Section 8 scenarios remain FUTURE SPECIFICATIONS — NOT RUN.

**Round 3.6 scope (authorized artifact set)**: This revision is the Round 3.6 Stage-D Coverage and DDL-Isolation Addendum. It modifies **only** `review-artifacts/phase-0.28.2-architecture-decisions.md` on the already-existing review branch and closes exactly two future-test coverage gaps left by Round 3.5: (1) **stage-D coverage** — five separate direct-helper tests for `validate_source_body_bindings(srow, bodies)`, one per embedded investigation/plan format-version field, each altering only that one field and asserting `StoreError` (Section 8, R3.4-A8c-1 through R3.4-A8c-5); and (2) **DDL isolation** — for each of the three `source_snapshots` format-version columns, a valid version-1 control insert paired with an otherwise identical insert changing only that column to `2`, asserting the `CHECK` rejects the latter (Section 8, R3.4-A7a-1 through R3.4-A7a-3). Section 3.16 records the disposition. Round 3.6 does not reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, R3.4-A's semantic body-to-snapshot binding, or Round 3.5's validation-boundary split; it adds no API, route, table, column, event literal, dependency, serialization version, format version, or owner decision, and changes no product behavior, schema, or runtime behavior. No database was opened, no DDL was executed, and no product test was run; the expanded Section 8 scenarios remain FUTURE SPECIFICATIONS — NOT RUN.

**Baseline correction from previous addendum**: The previous document claimed main was `fd8ad12ec1e46d7ae2ced437aeae44afc6760a73` and that PR #18 was unmerged. That claim is **false**: `fd8ad12...` returns "No commit found for SHA" from GitHub. The live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`, which is the PR #18 merge commit. (Historical correction record; current publication state is Section 1.)



---

## 2. Repository Fact Table (Source-Grounded)



| Fact | Source Path | Line Ranges | Verified Statement |

|------|-------------|-------------|-------------------|

| **Persistence implementation** | `services/incident_service/store.py` | Entire module | The persistence file is `services/incident_service/store.py`. No root-level `store.py`; the Python module `services.incident_service.store` is the sole persistence path. |

| **Current operational tables** (`SCHEMA_STATEMENTS` in `store.py`) | `services/incident_service/store.py` | `SCHEMA_STATEMENTS` starts at line 49 | Tables: `telemetry_observations`, `incidents`, `alerts`, `incident_events`, with their indexes. No `execution_audit_events`, `operation_proposals`, or `request_idempotency` tables yet — those are additive Phase 0.28.2 tables. |

| **`IncidentStore.initialize()`** (`store.py`) | `services/incident_service/store.py` | Lines 341-351 | Uses `SCHEMA_STATEMENTS` with `CREATE TABLE IF NOT EXISTS`; idempotent; does **not** assign an application schema version or run ordered migrations. `PRAGMA user_version` is not set. |

| **Source reconstruction chain** | `services/incident_service/` | `get_incident_evidence()` → `build_evidence_snapshot()` → `investigate()` → `plan_remediation()` | Already implemented through one coherent bundle read inside a deferred read transaction. The chain is: `get_incident_evidence()` loads the incident + events + trigger observation + bounded telemetry window → `build_evidence_snapshot()` constructs the Phase 0.25 evidence body using original serialization → `investigate()` builds the Phase 0.26 investigation using deterministic helpers → `plan_remediation()` builds the Phase 0.27 remediation plan using the planner. All share a coherent captured evidence bundle. |

| **Phase 0.28.1 contracts** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Entire module | Defines: `SourceSnapshotDigests`, `SourceSnapshotReference`, `OperationProposal`, `RequestIdempotencyScope`, `RequestIdempotencyRecord`, `AuditEvent`, `OperationProposal`, `ProposalLifecycleState`, `AuditEventType` vocabulary. No execution capability; shapes only. |

| **`AuditEventType` literal vocabulary** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 264-308 | Exact literals at lines 264-308 (43 values, incl. `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`). **Does NOT** define `proposal_rejected` (it defines `approval_rejected`). Phase 0.28.2's `execution_audit_events` CHECK admits only the six values in Section 5.4, of which four are emitted by the specified flow (`proposal_created`, `proposal_blocked`, `request_idempotency_replay`, `request_idempotency_conflict`); `source_snapshot_reconstructed` and `source_snapshot_validated` are contract vocabulary deferred by this phase (Section 6.4). Use exact existing values; do not invent event names. |

| **Controlling audit table name** | Task specification; verified against `execution_contracts.py` | — | `execution_audit_events`. Do not silently rename to `audit_events`; any proposed rename needs explicit rationale and a documented compatibility decision. Default to `execution_audit_events`. |

| **`SourceSnapshotReference` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 454-470 | `snapshot_id: Identifier`, `incident_id: Identifier`, `incident_version: StrictInt` (0 ≤ v ≤ 2^53), `incident_status: IncidentStatus`, `digests: SourceSnapshotDigests`, `source_snapshot_sha256: Sha256Hex`, `captured_at: AwareTimestamp`, `hashes_computed_by: Literal["server"] = "server"` |

| **`SourceSnapshotDigests` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 439-451 | `evidence_format_version: Literal[1]`, `investigation_format_version: Literal[1]`, `remediation_plan_format_version: Literal[1]`, `evidence_sha256: Sha256Hex`, `investigation_sha256: Sha256Hex`, `remediation_plan_sha256: Sha256Hex` |

| **`OperationProposal` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 748-758 | `proposal_id: Identifier`, `incident_id: Identifier`, `intent: OperationIntent`, `source_snapshot: SourceSnapshotReference`, `created_at: AwareTimestamp`, `proposal_sha256: Sha256Hex` |

| **`OperationProposal._validate_proposal`** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 763-771 | Validator requires `source_snapshot.incident_id == incident_id`, then `_assert_contract_hash(hash_field="proposal_sha256", record_type="operation-proposal")`, which recomputes `canonical_contract_sha256(model, record_type=..., exclude=("proposal_sha256",))` — the hash **excludes `proposal_sha256` itself**. |

| **`seal_operation_proposal()`** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 774-782 | Builds an `OperationProposal` and computes `proposal_sha256` via `_seal_contract` over all fields except `proposal_sha256`. |

| **`RequestIdempotencyScope` class** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1821-1827 | `actor_id: Identifier`, `request_operation: Identifier`, `resource_scope: Identifier`. The baseline contract test fixture (`test_execution_contracts.py`, `request_scope()` helper) uses `request_operation="proposal.create"` and `resource_scope="incident-1"` as illustrative values only. |

| **`OperationIntent` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 674-700 | `operation_id: OperationId`, `operation_version: StrictInt` (1 ≤ v ≤ 2^53), `execution_profile: ExecutionProfile = "simulation_only"`, `parameters: OperationParameters`, `parameters_sha256: Sha256Hex`, `target: OperationTarget`, `preconditions: tuple[OperationPrecondition, ...]`, `expected_postconditions: tuple[ExpectedPostcondition, ...]`, `verifier_strategy_id: Identifier`, `verifier_strategy_version: StrictInt`, `policy_version: PolicyVersion`, `max_attempts: Literal[1] = 1`, `material_incident_fields: tuple[MaterialIncidentField, ...]` |

| **`RequestIdempotencyScope` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1821-1826 (class at 1821; fields at 1825-1827 in the extracted baseline text) | `actor_id: Identifier`, `request_operation: Identifier`, `resource_scope: Identifier` |

| **`RequestIdempotencyRecord` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1829-1842 | `idempotency_key_sha256: Sha256Hex`, `scope: RequestIdempotencyScope`, `request_payload_sha256: Sha256Hex`, `linked_resource_type: OperationScope`, `linked_resource_id: Identifier`, `response_reference: BoundedText`, `created_at: AwareTimestamp`, `status: Literal["ACTIVE", "TOMBSTONE"] = "ACTIVE"`, `tombstoned_at: AwareTimestamp | None = None` |

| **`request_idempotency_key_sha256()` helper** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1862-1880 | `hash canonical({"key": raw_key, "scope": scope.model_dump(mode="python")}, record_type="request-idempotency-key", contract_version=1)`. **Hashes raw_key + scope only; does NOT hash the request payload.** |

| **`seal_audit_event()` helper** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 1791-1805 | Builds an audit event and computes `event_sha256` over the canonical content; `details` is materialized into sorted tuple form before hashing. |

| **`ActorContext` fields** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 524-550 | `actor_id: Identifier`, `actor_type: ActorType` (human_operator/service_principal/test_identity), `identity_provider: Identifier`, `identity_source: Literal["trusted_identity_provider"] = "trusted_identity_provider"`, `authenticated: Literal[True] = True`, `roles: tuple[Identifier, ...]`, `authenticated_at: AwareTimestamp`, `expires_at: AwareTimestamp | None` |

| **`IncidentStatus` values** (`schemas.py`) | `services/incident_service/schemas.py` | — | `OPEN`, `INVESTIGATING`, `ESCALATED`, `RESOLVED` |

| **`OperationScope` literal** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Line 224 | `proposal`, `approval`, `execution`, `reconciliation` |

| **`PHASE_028_MINIMUM_MATERIAL_FIELDS`** (`execution_contracts.py`) | `services/incident_service/execution_contracts.py` | Lines 327-338 | frozenset: `incident_id`, `incident_version`, `incident_status`, `service_name`, `environment`, `target_id`, `target_version`, `target_current_marker` |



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

- **Resolution**: The revised addendum defines the exact storage representation that durably preserves the immutable bodies needed for round-trip, auditability, and recomputation. Each body is stored with its original serialization format and per-phase digest. The aggregate `source_snapshot_sha256` envelope binds the snapshot reference and the exact persisted bodies (or byte-level hashes computed over the exact persisted bytes) as well as the three legacy source digests and format versions. On read, the server reconstructs each body using its original format/serializer/hash function and recomputes the aggregate snapshot digest. If stored content is malformed, has a format version mismatch, a digest mismatch, or describes a different incident or captured incident metadata than the persisted row, the record is rejected. The exact ordered read checks — additive body hashes, persisted format versions, original phase body contracts and legacy digests, semantic body-to-snapshot identity and captured-metadata bindings, complete reference comparison, then the aggregate envelope — are normative in Section 4.3 (R3.3-B; the semantic stage is R3.4-A).



  **Exact storage representation**:

  - `evidence_body: TEXT` — Phase 0.25 evidence snapshot, serialized using Phase 0.25 serializer/hash helper, original format preserved (NOT re-hashed with ARES-CANONICAL-JSON-V1)

  - `investigation_body: TEXT` — Phase 0.26 investigation report, serialized using Phase 0.26 deterministic helper, original format preserved

  - `remediation_plan_body: TEXT` — Phase 0.27 remediation plan, serialized using Phase 0.27 planner, original format preserved



  **Source format version and original per-phase digest**:

  - `evidence_format_version = 1` with `evidence_sha256` computed over the exact Phase 0.25 serialized bytes using Phase 0.25 hash function

  - `investigation_format_version = 1` with `investigation_sha256` computed over the exact Phase 0.26 serialized bytes using Phase 0.26 hash function

  - `remediation_plan_format_version = 1` with `remediation_plan_sha256` computed over the exact Phase 0.27 serialized bytes using Phase 0.27 hash function



  **Persisted-body hash of exact stored representation**: Each new body hash is `hashlib.sha256(body.encode("utf-8")).hexdigest()` over the exact Python `str` bound to the SQLite TEXT column (`evidence_body`, `investigation_body`, `remediation_plan_body`). On read, the returned `str` is encoded as UTF-8 again and re-hashed. The legacy body is not parsed/reserialized before this check, and this is not described as physical page bytes.



  **Aggregate `source_snapshot_sha256` envelope**: Computed only via `canonical_sha256(snapshot_hash_envelope, record_type="source-snapshot-reference", contract_version=1)` (see exact envelope in Section 4.2). The envelope contains every `SourceSnapshotReference` field except the self-hash `source_snapshot_sha256` — including `hashes_computed_by="server"` — plus a nested `body_sha256` object with `evidence_body_sha256`, `investigation_body_sha256`, `remediation_plan_body_sha256`. Section 4.2, Section 5.1 DDL, insertion, and retrieval use this identical shape.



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



  **Immutability and tamper detection**: The `proposal_sha256` is computed from the canonical content of the full `OperationProposal` (including nested `OperationIntent`, `source_snapshot` reference, and all fields) **excluding `proposal_sha256` itself** (the `_assert_contract_hash`/`seal_operation_proposal` semantics at `execution_contracts.py:763-782`). Any modification to any hashed field causes the hash to mismatch on recomputation, which is detected on read. The database column `proposal_sha256` is the exact contract field name. No UPDATE is permitted on the proposal row after creation (enforced by application boundary and, optionally, a DB trigger that rejects UPDATE on `operation_proposals`; if a trigger is used, it uses RESTRICT action, never CASCADE or SET NULL).



  **Source snapshot agreement and the two validation modes (Remediation B)**: The proposal's embedded `source_snapshot_id` must match the exact stored `source_snapshots.snapshot_id` row. Two distinct validation modes apply and must never be conflated (full specification in Section 6.0/6.3): **creation freshness** (new proposal only — the captured snapshot's `incident_id`/`incident_version`/`incident_status` must still equal the incident's current state re-read inside the final write transaction; mismatch prevents creation) versus **historical proposal binding + snapshot integrity** (retrieval/replay only — the persisted proposal is validated against the snapshot it originally captured; the incident's later current version is *not* compared, so an intact historical proposal remains replayable after the incident changes). The word **stale** is used in this document only qualified as *creation-freshness failure* or *persisted-record integrity failure*; never bare.



  **Proposal body/SQL-projection integrity (Remediation E)**: `proposal_body` is the authoritative complete canonical serialized `OperationProposal`. `proposal_sha256` is verified by the existing model validator, which recomputes the canonical hash **excluding `proposal_sha256` itself** (`execution_contracts.py:763-771`, via `_assert_contract_hash`). The exact projection inventory is in Section 5.2. On read, any parse, validator, hash, or projection mismatch rejects the row deterministically — never silently repair, prefer one representation, or return a partially trusted proposal.

**Proposal-sha256 self-exclusion (Remediation E)**: The `proposal_sha256` is verified by the existing model validator, which recomputes the canonical hash **excluding `proposal_sha256` itself** (`execution_contracts.py:763-771`, via `_assert_contract_hash`). The hash comparison explicitly strips `proposal_sha256` from the canonical body before computing the expected value; any description of `proposal_sha256` as a hash over every field without this exception is inaccurate. The database column `proposal_sha256` is the exact contract field name, not a hash over every field including itself.



### 3.4 Audit table must match the full AuditEvent contract (Resolved)

- **Previous defect**: The current draft's `execution_audit_events` schema had an integer event ID, a "system" | "operator" actor, no `event_sha256`, and destructive foreign-key actions (`ON DELETE CASCADE`/`SET NULL`).

- **Resolution**: Redesigned around the actual `AuditEvent` contract:



  **`event_id`**: Exact string `Identifier` (e.g., `"event-1"`), not an integer-only surrogate. `PRIMARY KEY` is the application-assigned identifier `event_id: Identifier`.



  **`event_type`**: Exact existing `AuditEventType` literal values only. The four values emitted by Phase 0.28.2 are `proposal_created`, `proposal_blocked`, `request_idempotency_replay`, `request_idempotency_conflict`; `source_snapshot_reconstructed` and `source_snapshot_validated` are admitted by the CHECK as deferred contract vocabulary and are **not emitted** in this phase (Section 6.4). **No** `proposal_rejected` or other invented values.



  **`occurred_at`**: ISO 8601 UTC timestamp (TEXT).



  **`actor`**: Complete optional `ActorContext` value, NOT flattened to "system" \| "operator" enum. Stores the full `ActorContext` as a JSON string (canonical serialized form) or `NULL` if not applicable. The `ActorContext` includes `actor_id`, `actor_type`, `identity_provider`, `identity_source`, `authenticated`, `roles`, `authenticated_at`, `expires_at`.



  **Authoritative body vs. SQL projections**: `event_body` (TEXT NOT NULL) is the authoritative complete canonical serialized `AuditEvent` and preserves every contract field, including all optional provenance fields (`approval_id`, `execution_id`, `attempt_id`, `lease_id`, `fencing_token`, `operation_id`, `operation_version`, `verifier_strategy_id`, `verifier_strategy_version`, `source_snapshot_sha256`, `source_digests`, `execution_idempotency_key_sha256`, `policy_version`, `state_before`, `state_after`, `reason_code`). Only the minimal explicit projections in Section 5.4 are separate SQL columns; the remaining fields live only in `event_body`. **The other provenance fields are NOT separate SQL columns in this design.** The projection inventory (Section 5.4) maps every SQL column to its `AuditEvent` field and exact read-time comparison rule.



  **Bounded, sorted, immutable `details`**: A JSON string of sorted `(key, value)` pairs, bounded keys and values, no sensitive detail keys (no `token`, `secret`, `password`, `credential`, `apikey`, `api_key`, `private_key`, `authorization`, `cookie`, `session`), no nested structures, no arrays. This matches the `AuditEvent` contract's `details` field. Keys must be bounded lowercase ASCII tokens (`AuditDetailKey`). Values are `AuditDetailValue` (StrictInt, StrictBool, or bounded string). Details must be sorted by key without duplicates.



  **`event_sha256`**: Integrity checksum, computed by `seal_audit_event()` using the canonical contract helper. **NOT** a signature or tamper-proof evidence against a privileged actor who can rewrite the database. The event is append-only by application and storage discipline.



  **No destructive FK actions**:

  - `FOREIGN KEY (incident_id) REFERENCES incidents(incident_id) ON DELETE RESTRICT` — prevents deleting an incident that has existing audit events; audit history must remain interpretable.

  - `FOREIGN KEY (proposal_id) REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT` — prevents deleting a proposal that has existing audit events; audit history must remain interpretable.

  - `FOREIGN KEY (source_snapshot_id) REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT` — prevents deleting a source snapshot that has existing audit events; audit history must remain interpretable.

  - `FOREIGN KEY (request_idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT` — prevents deleting an idempotency record that has existing audit events; audit history must remain interpretable. The projection name is the exact contract field `request_idempotency_key_sha256`; its FK references the request table PK `idempotency_key_sha256`.



  **No ON DELETE CASCADE or ON DELETE SET NULL** that destroys or rewrites audit history. Prefer RESTRICT for all relational references so a referenced object cannot be deleted while audit history needs it. The table must preserve an interpretable event if the referenced proposal/snapshot/idempotency record is retained for the audit retention period.



  **Emitted event types in Phase 0.28.2 (Remediation D, Option 2 — narrowed claim)**: Phase 0.28.2 **emits exactly four** `AuditEventType` values, each with a specified call path and transaction semantics in Section 6.4:

  - `proposal_created` — appended inside the creation write transaction when a new proposal is atomically created.

  - `proposal_blocked` — appended inside its own short write transaction recording a creation-freshness rejection (§6.3, B1-4/B1-5 blocked path). It is deliberately **not** written inside the failed creation transaction: no snapshot/proposal/idempotency row is persisted for a blocked creation, so the rejection event commits alone in a **separate** transaction that starts only after the creation transaction has rolled back and that rollback is confirmed (§6.3, §7.3). An event is never claimed to survive a rollback of the transaction that wrote it.

  - `request_idempotency_replay` — appended inside the re-read write transaction on the historical-replay path only after the persisted idempotency → proposal → snapshot chain is fully validated (§6.3, `validate_and_resolve_existing`).

  - `request_idempotency_conflict` — appended inside the write transaction on the payload-conflict path (and for a tombstone collision, Section 6.3).



  `source_snapshot_reconstructed` and `source_snapshot_validated` remain **contract vocabulary only** in Phase 0.28.2: reconstruction/validation work occurs in memory (and is verified again on read), but **no durable audit record is emitted for them in this phase**. They are deferred; the `execution_audit_events` CHECK still admits the literal values, but deferred literals must not be described anywhere as emitted. No new enum literals are added.



  **Transaction relationship**: `proposal_created`, `request_idempotency_replay`, and `request_idempotency_conflict` each commit atomically with the decision they describe (creation transaction, or the bounded re-read transaction) — the event is appended after the associated records are persisted within that same transaction; if the transaction rolls back, no event is written and the operation fails. `proposal_blocked` is the documented exception: it is appended in a **separate** bounded write transaction after the failed creation attempt has rolled back, and commits incrementally — it never carries partial proposal/idempotency data and never claims survival across a rollback.



### 3.5 Separate request-key fingerprint from request-payload fingerprint (Resolved)

- **Previous defect**: The pseudocode used `compute_request_payload_sha256(raw_key, scope)`, which is invalid. The contract helper `request_idempotency_key_sha256(raw_key, scope)` hashes raw key + scope only; it does not hash the request payload. The `RequestIdempotencyRecord` separately stores `request_payload_sha256`.

- **Resolution**: Two independent values are defined:



  1. **`idempotency_key_sha256`**: Uses the existing `request_idempotency_key_sha256(raw_key, scope)` exactly. Derived from raw key + scope (`actor_id`, `request_operation`, `resource_scope`). **Must never be logged, persisted, traced, returned, or placed in an audit detail as the raw key**. Only the SHA-256 hex fingerprint is persisted.



  2. **`request_payload_sha256`**: Computed from the existing typed, immutable, versioned `OperationIntent` — the normalized request intent. No undefined `normalized_request_intent` variable or partial dict is used. `OperationIntent` contains every operation-defining field: `contract_version` (versioned base), `operation_id`, `operation_version`, `execution_profile`, `parameters` and `parameters_sha256`, complete `target`, `preconditions`, `expected_postconditions`, `verifier_strategy_id`, `verifier_strategy_version`, `policy_version`, `max_attempts`, `material_incident_fields`. Compute exactly:

     ```python

request_payload_sha256 = canonical_contract_sha256(intent, record_type="request-payload")

```

     Do NOT pass `contract_version=` — `canonical_contract_sha256(model, *, record_type, exclude=())` derives it from `model.contract_version`. Do not combine key and payload into one hash. Excluded: raw key, scope (already in key hash), mutable server-reconstructed source data, capture timestamps, random proposal/snapshot IDs.



  **Invalid pseudocode removed**: The previous `compute_request_payload_sha256(raw_key, scope)` is removed. `idempotency_key_sha256` is NOT a hash of both the raw key and payload; that would deviate from the existing contract and prevent correct different-payload conflict detection under a stable key fingerprint.



  **No `expires_at`**: The `RequestIdempotencyRecord` has no `expires_at` field. Phase 0.28 has no request-idempotency garbage collection. Records are retained for the lifetime of the linked resource. If a future phase compacts it, a tombstone (see Section 3.6) retains enough identity to prohibit silent key reuse.



### 3.6 Remove fields not present in the contracts; correct retention (Resolved)

- **Removed**: `expires_at` from `request_idempotency` — the current `RequestIdempotencyRecord` has no such field.

- **Retention**: Request-idempotency records are retained for at least the lifetime of the linked resource. A future compaction must retain a tombstone with `key_fingerprint`, `scope`, `request_payload_hash`, `linked_resource_identity`, `response_reference/creation details` required by the contract, and `tombstoned_at`. Never silently treat an old key as new.

- **`linked_resource_type`**: Must align with the actual `OperationScope` contract. Phase 0.28.2 persists proposal requests only; the authorized phase invariant is `linked_resource_type = 'proposal'`. The full OperationScope literal set is `{proposal, approval, execution, reconciliation}`, but this creation path writes only `proposal`‑typed records with an explicit phase‑scope rationale.

- **Tombstone semantics**: A tombstone is NOT an arbitrary time-based expiry. Do not invent an expiry window or permit purge while the linked resource is still retained. Phase 0.28.2 performs no idempotency garbage collection and does not delete proposals, so no tombstone is created in this phase; the `ON DELETE RESTRICT` FK means a referenced proposal cannot be deleted while referenced. A future tombstone/compaction model that conflicts with these FKs or the contract is a deferred owner decision, not an invented workflow.



### 3.7 Fix the request-idempotency event and replay semantics (Resolved)

- **Revised algorithm paths** (detailed in Section 6):



  1. **First request**: No existing row → source chain reconstruction → begin exclusive write transaction (`BEGIN IMMEDIATE`) → re-check within transaction → atomically persist snapshot bodies, exact proposal body, request-idempotency record, and `proposal_created` audit event → commit. All-or-nothing: if any insert fails, roll back the entire transaction.



  2. **Same scope + same key + same payload (historical replay, Remediation B2)**: Return the original linked proposal and the original persisted `response_reference` (returned unchanged, `BoundedText` only) only after persisted-integrity checks pass: the key-digest, exact-expected-scope, and linked-resource-type binding (R3.1-B), then proposal body/hash/projections, the proposal-to-expected-scope incident binding (`proposal.incident_id == expected_scope.resource_scope`, R3.2-C), the record-to-proposal payload binding (`record.request_payload_sha256 == canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")`, R3.3-A), and the full snapshot validation — all three stored body-hash projections against the exact retrieved TEXT (R3.3-B A), all three format-version projections against the proposal reference (R3.3-B B), each stored body re-validated and re-digested with its original Phase 0.25/0.26/0.27 contract and hash semantics (R3.3-B C), the semantic body-to-snapshot bindings for every embedded incident ID, the evidence captured incident version/status, all embedded format versions against the persisted row and the pinned supported constants (R3.4-A D), every reference field compared against its stored row (R3.3-B E), and only then the aggregate envelope (R3.3-B F) — never against the incident's current version/status. Do not rebuild the source chain if the fast lookup finds it; do not create a second snapshot, proposal, or `proposal_created` event.



  3. **Same scope + same key + different payload**: Stable 409-style conflict result (`IdempotencyConflictResult`, code `IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_REQUEST`); do not modify the original resource or idempotency record; do NOT return the existing proposal ID as if it were a successful replay/creation. Append `request_idempotency_conflict` inside the same bounded write transaction (fast pre-check re-enters a write transaction and re-reads under `BEGIN IMMEDIATE`; race path appends inside the already-open transaction — never a nested write transaction). A different incoming payload is classified as this ordinary conflict **only after** the record-to-proposal payload binding of path 2 has passed (R3.3-A) and the linked source chain has passed the complete A–F validation including the R3.4-A semantic binding: if the stored row's `request_payload_sha256` does not describe the intent inside its own linked proposal, or any stored body does not describe the persisted snapshot's incident and captured metadata, the row is corrupt and the request fails closed instead — never as a conflict, never as a replay.



  4. **Concurrent identical requests**: One winner creates exactly one snapshot, proposal, idempotency record, and creation event; the loser rechecks and replays the winner (returns the existing linked proposal).



  5. **Concurrent different-payload requests sharing the same scoped key**: One winner; the other conflicts; no duplicate proposal/resource.



  6. **Failure before commit**: No partial snapshot/proposal/idempotency/creation-audit records. Transaction rolls back entirely.



  7. **Commit succeeded but response was lost**: Retry returns the original resource/response (fast lookup by key sha256, then recheck within transaction).



  8. **Different actor, operation, or resource scope**: No collision. `request_idempotency_key_sha256(raw_key, scope=s1)` differs from `request_idempotency_key_sha256(raw_key, scope=s2)` because scope is included in the hash.



  9. **Tombstone replay**: Status `TOMBSTONE` (future compaction only; none in Phase 0.28.2) prevents silent key reuse; a new request with the same raw key is rejected as a stable conflict.



  **Replay vs. conflict audit events**: `request_idempotency_replay` is emitted when the same scope/key/payload replays the original proposal (no new resource created). `request_idempotency_conflict` is emitted when the same scope/key has a different payload (conflict result returned — never the existing proposal ID in a success-shaped result). Both events are appended transactionally on EVERY replay/conflict path (fast pre-check re-read under write transaction, and race path inside the already-open transaction), without creating a new proposal/snapshot or changing the original idempotency row. If audit append/commit fails, the transaction rolls back and the operation fails; no event is claimed recorded.

  **Persisted-integrity failures emit neither event (R3.3-A/R3.3-B)**: a failed key/scope/linked-type binding, a failed proposal or canonical-body check, a failed record-to-proposal payload binding, or any failed stored-source-hash/version/legacy-digest/semantic-body-binding/reference/envelope check raises the existing bounded `StoreError` and rolls the transaction back. It is never downgraded to `IdempotencyConflictResult`, never returned as a replay, and appends **no** `request_idempotency_replay` and **no** `request_idempotency_conflict` event.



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

def _migrate(self) -> int:

    """IncidentStore method; sole migration algorithm (Section 7.2 only refers here)."""

    with self._connect() as connection:

        # _connect enables foreign_keys/busy_timeout BEFORE any transaction (actual store.py:288).

        foreign_keys_enabled = connection.execute("PRAGMA foreign_keys").fetchone()[0]

        if foreign_keys_enabled != 1:

            raise StoreError("SQLite foreign-key enforcement is unavailable")

        # DDL uses json_valid(): probe before any DDL, fail closed if unavailable.

        if connection.execute("SELECT json_valid('{}')").fetchone()[0] != 1:

            raise StoreError("SQLite JSON functions are unavailable (required by Phase 0.28.2 DDL)")

        # R3.1-A — choose the FK-validation strategy BEFORE any DDL. Positive result-shape

        # detection only; a silently ignored PRAGMA is never read as success. If no strategy can

        # prove every FK with equivalent semantics on this runtime, this raises here, before

        # any DDL statement or data mutation (§7.6.3).

        fk_strategy = select_foreign_key_validation_strategy(connection)

        try:

            with self._write(connection):  # sole BEGIN IMMEDIATE owner (store.py:311); no nesting

                current_version = connection.execute("PRAGMA user_version").fetchone()[0]

                if current_version == 0:

                    if is_database_empty(connection):

                        for stmt in SCHEMA_STATEMENTS:

                            connection.execute(stmt)

                        validate_baseline_schema(connection)

                    elif not validate_phase_0_27_schema_shape(connection):

                        raise StoreError("partial/corrupt unversioned database; cannot auto-upgrade")

                    connection.execute("PRAGMA user_version = 1")

                    current_version = 1

                if current_version == 1:  # separate if, not elif: fresh v0 reaches v2 in one invocation

                    apply_0_28_2_additive_migration(connection)

                    connection.execute("PRAGMA user_version = 2")

                    current_version = 2

                elif current_version != 2:

                    raise StoreError(f"unsupported schema version {current_version}; migration aborted")

                # All verification INSIDE the transaction, before COMMIT (context exit):

                verify_schema(connection)

                # R3.1-A — FK gate is capability-probed, never inferred from an empty result set.
                # collect_foreign_key_violations() positively detects PRAGMA foreign_key_check
                # (four-column shape) and otherwise uses the documented foreign_key_list
                # fallback for every FK in the baseline and Phase 0.28.2 schema; if any FK
                # cannot be verified with equivalent semantics it raises before this point.
                fk_violations = collect_foreign_key_violations(connection, strategy=fk_strategy)

                if fk_violations:

                    raise StoreError(
                        "foreign-key validation failed; migration aborted "
                        f"({len(fk_violations)} violation(s))"
                    )

                if connection.execute("PRAGMA user_version").fetchone()[0] != 2:

                    raise StoreError("schema version is not 2; migration aborted")

                return 2

        except sqlite3.OperationalError as exc:

            # Classify using sqlite_errorcode/ sqlite_errorname (Python 3.11+),
            # following the shared classifier from §7.4.
            # Python 3.10 does not have sqlite_errorcode or sqlite_errorname attributes;
            # on 3.10, fall through to the generic classification below.
            # Never infer BUSY from exception type or error-message text.
            primary_code = None
            if hasattr(exc, "sqlite_errorcode") and exc.sqlite_errorcode is not None:

                primary_code = exc.sqlite_errorcode & 0xFF

            if primary_code == 5:  # SQLITE_BUSY (including extended BUSY values)

                # lock/busy contention. Respect the existing 5-second configured timeout.
                # Do not retry DDL inside a partially completed transaction.
                if connection.in_transaction:

                    connection.execute("ROLLBACK")

                raise StoreError("schema migration blocked by database busy/lock contention; timeout of 5 seconds exhausted") from exc

            elif primary_code == 6:  # SQLITE_LOCKED (including extended LOCKED values)

                # a distinct locking/connection-use condition (same-connection contention).
                # It is NOT labelled a busy timeout; do not apply busy-retry semantics.
                if connection.in_transaction:

                    connection.execute("ROLLBACK")

                raise StoreError("schema migration blocked by SQLITE_LOCKED (same-connection/shared-cache contention)") from exc

            else:

                # Any other OperationalError (no/unknown code, or a different primary code):
                # propagate as a generic bounded storage/migration StoreError that does
                # not claim lock contention; include no invented exception type.
                # On Python 3.10 without sqlite_errorcode metadata, classify conservatively
                # as a generic operational/storage error.
                if connection.in_transaction:

                    connection.execute("ROLLBACK")

                raise StoreError("schema migration failed with an operational storage error") from exc

    # _connect finally closes the connection on every path.

```



  **Rollback specification**: If a migration fails partway through:

  1. Roll back DDL changes: All DDL statements within the transaction can be rolled back by SQLite `ROLLBACK`.

  2. After `ROLLBACK`, `user_version` is automatically restored to its pre-migration value as part of the atomic transaction rollback. No manual reset is needed or permitted.

  3. Test requirement: A test verifies "failed migration rollback of DDL and version value" — after a deliberate DDL failure, `user_version` is correctly restored and the database is in a consistent pre-migration state.



  **Transaction boundaries**: Given the existing `isolation_level=None` in `IncidentStore._connect(self)` (`store.py:288`, a context manager yielding the connection and closing it in `finally`):

  - `BEGIN IMMEDIATE` starts a write transaction immediately and can return `SQLITE_BUSY`.

  - `BEGIN DEFERRED` is the read transaction boundary.

  - SQLite does not provide multiple simultaneous writers or distributed/multi-node guarantees. Only one writer can hold the lock at a time.

  - Transactions do not nest. A migration runner must not call a method that starts its own `BEGIN IMMEDIATE` inside an already-open transaction. Use `SAVEPOINT` only when actual nested units are required and justified.

  - `PRAGMA foreign_keys` is verified `== 1` before entering the write transaction (SQLite: changing it inside a transaction is a no-op); `_connect` enables it before yield.

  **Probe result handling — no-row/malformed results fail closed (normative remediation).** The pseudocode expressions `…fetchone()[0]` below (§3.8 lines 463, 471, 489, 539; §7.6.3 fallback line 2690) are shorthand only. The implementation must route **every** such scalar probe through a bounded helper that treats a missing row (`None`), a `None` value, or a malformed/non-integer result as a bounded `StoreError` — never an unchecked `TypeError`/`IndexError`, and never as success. This applies to **all** migration/verification probes, not only `foreign_keys`:

  | Probe | Boundary | No-row / malformed behavior |
  |---|---|---|
  | `PRAGMA foreign_keys` | Pre-transaction (read on the `_connect` connection before `BEGIN IMMEDIATE`) | Bounded `StoreError` **before** any transaction opens or DDL runs |
  | `SELECT json_valid('{}')` | Pre-transaction, pre-DDL gate | Bounded `StoreError` before transaction/DDL (function unavailable or malformed result) |
  | Initial `PRAGMA user_version` read | Inside the migration write transaction | Bounded `StoreError` raised inside the transaction → full rollback, no stamp/DDL persists |
  | Post-migration `PRAGMA user_version` read | Inside the same transaction, pre-COMMIT verification | Bounded `StoreError` → rollback; never COMMIT on an unproven version |
  | Fallback `SELECT COUNT(*)` FK-violation count (§7.6.3) | Inside the transaction (post-migration verification) | Bounded `StoreError` → rollback; a missing/malformed count is never read as zero violations |

  Rationale: SQLite silently ignores unknown PRAGMAs, so an empty result is ambiguous (unsupported build vs. legitimately empty) — absence of a row is never evidence of capability or success (see §7.6 detection rule). Simulated cursor/result-shape tests (§8) prove helper logic against synthetic shapes only; they are **not** evidence that any old SQLite runtime was executed. This remediation adopts **no** SQLite minimum; the separate project-wide SQLite-minimum decision remains UNAPPROVED (§7.6.5).



  **Busy handling (no COMMIT retry claim)**: Use the source baseline `BUSY_TIMEOUT_SECONDS = 5.0` (`store.py:47`), connection `timeout`, and `PRAGMA busy_timeout`. `BEGIN IMMEDIATE` may return `SQLITE_BUSY` if another writer is active; `COMMIT` may return `SQLITE_BUSY` while a reader remains open and the transaction stays active. The chosen bounded policy: never retry DDL inside a partially completed transaction; if the timeout is exhausted, roll back any active transaction (`connection.in_transaction`) and raise a bounded `StoreError` — a later complete `initialize()` may retry from the prior version. Errors surface as `sqlite3.OperationalError`; inspect `sqlite_errorcode`/`sqlite_errorname` (Python 3.11+) where relevant. There is no `sqlite3.BusyError`; do not invent one. `_write()` rolls back if its body raises; it does NOT retry a failed COMMIT (see outer handler above).



  **Unknown/corrupt/partial schema must fail closed**: If the declared version does not match the actual schema shape, reject without mutation. Do not silently repair. The migration runner's schema validation step (T9 in the acceptance matrix) detects missing columns, indexes, foreign keys, unique constraints, incompatible DDL, and partial 0.28.2 table set.



  **Two independent connections/processes racing initialization**: Multiple processes can run migration; no corruption; `SQLITE_BUSY` handled by the bounded 5-second busy timeout; on exhaustion the active transaction rolls back with a bounded `StoreError` and a later complete `initialize()` may retry. One valid schema results. **Clarification (E3):** this describes SQLite transaction/busy handling and migration-race safety for same-host connections/processes only; it does **not** declare multi-instance ARES deployment supported. Owner-selected Choice 5 remains one active incident-manager instance using local same-host SQLite; relaxing that policy requires a separate coordination design, concurrency/locking/busy tests, and architecture review; shared/network filesystems and multi-host direct database access remain prohibited.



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

  - `FOREIGN KEY (request_idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT` — prevents deleting an idempotency record that has existing audit events; audit history must remain interpretable.



---

### 3.11 Round 3.1 adversarial closure (Resolved)

Round 3.1 is a narrow corrective supplement to the published Round 3 document. It does **not** reopen R3-A through R3-F; it reconciles exactly three defects found in independent review. The normative text and pseudocode were corrected in place — Section 3.8 (pre-DDL strategy selection and the FK gate), Sections 6.2/6.3/6.4 (expected-scope binding, blocked-transaction re-query, mandatory actor), Sections 7.2/7.4/7.5/7.6 (capability-probed FK and index verification, `main.sqlite_master` catalog), plus the Section 8 future-test matrix and the Section 10/11 checklists. This subsection records what changed and why.



**R3.1-A — SQLite compatibility without silently raising the project minimum (Resolved)**

- **Previous defect**: Section 7.5 specified `main.sqlite_schema` and `PRAGMA index_xinfo`, and Sections 3.8/7.4/7.5 used `PRAGMA foreign_key_check` as a mandatory migration gate, while the document simultaneously stated that the project does not pin a minimum SQLite runtime. Python 3.10's `sqlite3` requires only SQLite 3.7.15; `foreign_key_check` arrived in 3.7.16 and `index_xinfo` in 3.8.9. Unknown PRAGMAs are silently ignored, so "executed and returned zero rows" is not proof that the pragma is supported.
- **Resolution**: The schema catalog reads `main.sqlite_master` — the historical spelling, valid across the whole Python 3.10 SQLite range — so `main.sqlite_schema` is no longer the compatibility path. Index inspection positively feature-probes `index_xinfo` by returned column shape and, when unsupported, falls back to `index_list` + `index_info` plus a bounded, quote-aware tokenizer comparison against the stored `CREATE INDEX` SQL in `main.sqlite_master` (never a whitespace-stripping regex over quoted identifiers/literals). FK validation positively detects the four-column `foreign_key_check` result shape (`table`, `rowid`, `parent`, `fkid`) and otherwise uses a documented `foreign_key_list` fallback that covers every FK in the baseline and Phase 0.28.2 schema with SQLite's nullable-FK and composite-key semantics. Any capability that cannot be proven exactly is a fail-closed migration error **before DDL or data mutation** (Section 7.6).
- **Version policy**: `requires-python` is unchanged and **no** project-wide SQLite minimum is adopted or implied. A feature with no safe fallback is exposed as a narrowly scoped migration capability limitation that stops safely, not as a new runtime requirement. Formally raising the project minimum remains a **separate owner decision that is UNAPPROVED**.



**R3.1-B — Persisted replay record bound to the expected request scope (Resolved)**

- **Previous defect**: `validate_and_resolve_existing(...)` rebuilt a `RequestIdempotencyRecord` and checked `idempotency_key_sha256` and the payload hash, but never required `record.scope` to equal the scope derived for this request. A correctly shaped Pydantic record is not, by itself, proof that the persisted scope belongs to this request.
- **Resolution**: The helper receives `expected_scope`, built by the coordinator from the trusted internal `ActorContext.actor_id`, the coordinator-owned `PROPOSAL_CREATE_REQUEST_OPERATION` constant, and the server-resolved canonical incident identifier. Before any row may be classified as replay or payload conflict, all three of `record.idempotency_key_sha256 == looked_up_key_sha256`, `record.scope == expected_scope` (semantic model equality after Pydantic validation), and `record.linked_resource_type == "proposal"` must hold. A key-fingerprint or scope mismatch is a persisted-integrity failure: fail closed — never a replay, and never downgraded to a normal idempotency payload conflict. The identical checks run against the row re-read under `BEGIN IMMEDIATE`, not only the unlocked fast lookup (Section 6.2/6.3).
- **`response_reference` boundary**: The pinned `RequestIdempotencyRecord.response_reference` type is `BoundedText`; no URI, URL, proposal-ID encoding, or other semantic format is defined. The value is validated only by the existing field constraints and the record's linked-resource type/ID binding, and the **exact persisted value is returned unchanged** after all integrity checks. No scheme is invented and it is not parsed as a proposal ID. A stronger semantic binding would be a future owner/design decision, not a Round 3.1 invention.



**R3.1-C — Incident FK parent re-checked inside the blocked-event transaction (Resolved)**

- **Previous defect**: The blocked path used `freshness.incident_existed` — a fact captured during the creation transaction — to decide whether `proposal_blocked.incident_id` should reference the incident row in a later, separate transaction. A concurrent writer can delete the incident after the first transaction rolls back and before the blocked-event transaction begins, so the stale boolean could select a now-missing FK parent and make the audit insertion fail.
- **Resolution**: Inside the second, separate `BEGIN IMMEDIATE` transaction, the coordinator re-queries `incidents` for `freshness.incident_id` on the same connection and transaction that will insert the event, and derives the audit FK projection from **that** in-transaction result — never from `freshness.incident_existed`, which is no longer carried by the sentinel at all. Row present → `AuditEvent.incident_id` is the canonical stored incident ID; row absent → `AuditEvent.incident_id = None` with the attempted identifier retained only in the bounded, non-relational `requested_incident_id` detail. One sealed `AuditEvent` remains the sole source of every SQL projection. The trusted `ActorContext` stays mandatory (no "when available" attribution, no synthesized fallback actor, no unattributed success event), the confirmed-rollback rule is unchanged, and the FK-safe NULL projections for absent proposal, snapshot, and idempotency parents are retained without weakening any FK (Section 6.3/6.4).



**Preservation statement**: R3-A (historical replay integrity; no source reconstruction for a known key; no current-incident freshness comparison on a historical replay), R3-B (trusted actor plus server-derived scope), R3-C (separate blocked-event transaction only after confirmed rollback), R3-D (coordinator-local freshness sentinel, result union, canonical proposal body), R3-E (exact schema recognition, explicit `integrity_check` policy), and R3-F (Python 3.10 exception-metadata fallback, `SQLITE_BUSY` versus `SQLITE_LOCKED` semantics, rollback confirmation) are retained unchanged apart from the three corrections recorded above.



---

### 3.12 Round 3.2 consistency closure (Resolved)

Round 3.2 is a narrow corrective supplement to the published Round 3.1 document. It does **not** reopen R3-A through R3-F or R3.1-A through R3.1-C; it reconciles exactly four consistency defects found in independent review. The normative text was corrected in place — Section 5.3 (idempotency SQL ↔ contract mapping), Sections 6.2/6.3/6.4/6.5 (fast lookup, locked read, replay binding), Sections 7.5/7.6 (index inspection and helper contracts), plus the Section 8 future-test matrix, the Section 10/11 checklists, and Appendix B. This subsection records what changed and why.

**R3.2-A — Idempotency SQL column matches the declared schema (Resolved)**

- **Previous defect**: Section 5.3 declares the column `scope`, but the Section 6.3 fast lookup selected `scope_json` and the replay helper read `existing.scope_json`. No `scope_json` column exists in the DDL, so the described query could not execute against the schema the same document defines.
- **Resolution**: The declared DDL column `scope` is the single storage location for the serialized `RequestIdempotencyScope`, and the contract field it maps to is `RequestIdempotencyRecord.scope`. The B0 fast pre-check now selects only `SELECT 1 FROM request_idempotency WHERE idempotency_key_sha256 = :k` and derives `fast_hit` from row presence; it reads no other column and trusts no unlocked value. The locked read is owned by an explicitly specified `query_idempotency_record(...)` returning a `PersistedIdempotencyRow` whose field names are exactly the DDL column names, including `scope`. The replay helper validates that value with `RequestIdempotencyScope.model_validate_json(existing.scope)`. No `scope_json` column, alias, or attribute remains anywhere, and Section 5.3 carries the complete column ↔ contract field mapping and the write/read helper contracts.

**R3.2-B — Both index-inspection paths complete and compatible (Resolved)**

- **Previous defect 1**: `INDEX_LIST_REQUIRED` required `("seq", "name", "unique", "origin")`. On runtimes before SQLite 3.8.9, `index_list` returns only three columns (`seq`, `name`, `unique`), so the documented fallback would fail its own shape check on the exact runtimes it existed to support — while the project pins no SQLite minimum above Python 3.10's 3.7.15 floor.
- **Previous defect 2**: the `index_xinfo` branch returned an `IndexDefinition` without `unique` (and without owning-table identity), while the prose claimed both branches verified uniqueness.
- **Resolution**: The mandatory `index_list` shape is the three columns that exist across the stated runtime floor; `origin` and `partial` are optional metadata read by column name only and never required. Both branches first prove `index_list(table_name)` membership, then validate the `main.sqlite_master` row (`type='index'`, exact name, `tbl_name == table_name`), require and parse the stored `CREATE INDEX` SQL, and cross-check the parsed definition against the PRAGMA result. The modern branch obtains uniqueness from `index_list` and compares key columns, order, direction, collation, and partial status against `index_xinfo`; the fallback derives them from `index_info` plus the bounded parser and compares any exposed `origin`/`partial` metadata against the stored SQL. Both branches return the identical `IndexDefinition` field set (owning table, ordered key columns, per-column direction, per-column collation, `unique`, `partial`, WHERE tokens), which `verify_schema` compares exactly against the pinned inventory. A missing, malformed, over-bound, or disagreeing stored SQL definition fails closed.

**R3.2-C — Validated proposal bound to the expected incident scope (Resolved)**

- **Previous defect**: replay validation checked the key digest, the expected scope, the linked resource type, and the proposal/snapshot chain, but never required the validated proposal to belong to `expected_scope.resource_scope`. A scope-correct record could link to a structurally valid proposal/snapshot chain for a different incident, because those two records agree with each other.
- **Resolution**: After the proposal and snapshot are validated and before any replay event is appended, the helper requires `proposal.incident_id == expected_scope.resource_scope`. A mismatch is a persisted-integrity failure raised as the existing bounded `StoreError`: never a replay, never a payload conflict, and never accompanied by a `request_idempotency_replay` event. No new public error code, result type, or endpoint is introduced, and the existing checks — proposal incident equals snapshot incident, and no comparison of historical snapshot state against the incident's current mutable state — are preserved.

**R3.2-D — Every helper and type in the compatibility pseudocode is defined (Resolved)**

- **Previous defect**: Section 7.6 called `application_tables`, `read_schema_catalog_sql`, `parse_create_index_sql`, `quote_identifier`, `IndexDefinition`, `SchemaObject`, and `ForeignKeyViolation` without an explicit contract or an exact reference to an already-defined contract.
- **Resolution**: Section 7.6 now carries an explicit helper/type inventory plus exact contracts for each identifier it uses: read-only signatures, input trust boundaries, returned fields, failure behavior, bounded parsing rules, and identifier/quoting rules. `application_tables` is pinned to the expected eight-table inventory and the single allowed `sqlite_sequence` internal object, so an unexpected table can never be silently skipped. The `CREATE INDEX` parser is limited to the known ARES flat forms and fails closed outside them. Nothing here creates a general-purpose SQLite parser or a second schema authority.

**Preservation statement**: R3-A (historical replay integrity; no source reconstruction for a known key; no current-incident freshness comparison on a historical replay), R3-B (trusted actor plus server-derived scope), R3-C (separate blocked-event transaction only after confirmed rollback), R3-D (coordinator-local freshness sentinel, result union, canonical proposal body), R3-E (exact schema recognition, explicit `integrity_check` policy), R3-F (Python 3.10 exception-metadata fallback, `SQLITE_BUSY` versus `SQLITE_LOCKED` semantics, rollback confirmation), R3.1-A (`main.sqlite_master` catalog, capability-probed compatibility, no raised project minimum), R3.1-B (expected-scope binding, `response_reference` boundary), and R3.1-C (in-transaction blocked-event FK parent re-query, mandatory actor attribution) are retained unchanged apart from the four corrections recorded above. All four owner decisions remain **UNAPPROVED** and implementation remains unauthorized.



---

### 3.13 Round 3.3 integrity closure (Resolved)

Round 3.3 is a narrow corrective supplement to the published Round 3.2 document. It does **not** reopen R3-A through R3-F, R3.1-A through R3.1-C, or R3.2-A through R3.2-D; it closes exactly two persisted-integrity gaps found in independent full-architecture review. The normative text was corrected in place — Section 4.2/4.3 (snapshot projection and retrieval recomputation), Section 5.1/5.2/5.3 (source row projection, proposal read validation, payload-hash linkage), Sections 6.1/6.3/6.4/6.5 (replay algorithm order, audit semantics, invariants) — plus the Section 8 future-test matrix, the Section 9 residual-risk wording, the Section 10/11 checklists, and Appendix B source citations. This subsection records what changed and why.

**R3.3-A — Idempotency payload hash re-bound to the linked proposal's exact intent (Resolved)**

- **Previous defect**: Section 6 computed the incoming `request_payload_sha256` from the request's validated `OperationIntent`, persisted that value in `request_idempotency.request_payload_sha256`, and on a replay candidate separately loaded and validated the linked `OperationProposal` (including its self-excluded `proposal_sha256`). Those checks prove different things: `proposal_sha256` proves the proposal is internally consistent, and the incoming-versus-record comparison proves the retry matches the stored value. Neither proves that the stored value describes the intent inside the linked proposal. An ACTIVE row could therefore carry the payload hash of intent B while linking to a valid sealed proposal containing intent A, and a retry carrying intent B could pass the incoming-versus-record comparison and be returned as a successful replay of proposal A.
- **Resolution**: For every ACTIVE record the replay helper now requires `record.request_payload_sha256 == canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")`. The recomputation uses the exact pinned helper signature — no `contract_version=` argument (it is derived from the validated model), no partial dict, no reconstructed field subset, and no raw idempotency key in this payload hash. The binding is checked **before** any replay event, **before** any replay result, and **before** an incoming payload mismatch may be classified as an ordinary conflict. A mismatch is a persisted-integrity failure raised as the existing bounded `StoreError`: it is never a replay, never an `IdempotencyConflictResult`, and appends neither `request_idempotency_replay` nor `request_idempotency_conflict`; the transaction rolls back under the existing transaction policy. No new public API, stable error code, event literal, SQL column, table, dependency, or contract field is introduced. Known-key replay still skips source reconstruction and remains historically replayable while its persisted chain is intact; no comparison is made against the incident's current mutable version/status.
- **Tombstone ordering (explicit)**: the `TOMBSTONE` classification is deliberately kept **before** the ACTIVE-record proposal/snapshot validation. Phase 0.28.2 creates no tombstones, defines no GC, and a tombstone row is a retention marker that forbids silent key reuse rather than a replayable record; requiring it to satisfy the ACTIVE payload/proposal binding would invent compaction semantics this phase does not have, while the existing retention and `ON DELETE RESTRICT` rules already prevent the linked proposal from vanishing. A tombstone therefore still returns the documented stable conflict and is never replayed.

**R3.3-B — Complete persisted source-snapshot projection and legacy-digest validation (Resolved)**

- **Previous defect 1**: Section 5.1 declares `evidence_format_version`, `investigation_format_version`, `remediation_plan_format_version`, `evidence_body_sha256`, `investigation_body_sha256`, and `remediation_plan_body_sha256`, but the Section 6.3 replay `SELECT` read none of them. The pseudocode recomputed the three body hashes and injected literal format versions of `1` into the aggregate-envelope builder, so the recomputed body hashes were never compared with the persisted body-hash projections and no persisted format-version projection was ever read or compared with the proposal's `SourceSnapshotReference.digests`.
- **Previous defect 2**: Section 4.3 required the original Phase 0.25–0.27 digest checks to be preserved, but the replay algorithm never specified how each stored body is validated against its original phase contract/serializer/hash rules. Comparing the three legacy digest columns with the proposal reference alone does not prove that a digest describes its corresponding stored body.
- **Resolution**: the replay read now selects every `source_snapshots` column through a named projection type (`PersistedSourceSnapshotRow`, exact DDL names, DDL order) and validates in this order: (A) each additive body hash recomputed over the exact `str` returned by SQLite, UTF-8 encoded, and compared with its persisted `*_body_sha256` column — no parse or reserialize before this additive check; (B) all three persisted format-version columns read and compared with the corresponding fields of the validated proposal's `SourceSnapshotReference.digests`; (C) each stored body parsed and validated against its original phase contract and re-digested with that phase's pinned hash semantics, then compared with both its persisted legacy digest column and the proposal reference; (E) every `SourceSnapshotReference` field compared with its stored row; and only then (F) the Section 4.2 aggregate envelope recomputed and compared. (Round 3.4-A inserts the semantic body-to-snapshot stage as D between C and E; that insertion is recorded in Section 3.14 and changes nothing else in this R3.3-B rule.) Any missing, unsupported, or mismatched version, any failing body hash, legacy digest, cross-link, projection, or envelope fails closed as the bounded `StoreError` with no audit event and no replay. Bodies are never silently repaired, reserialized, normalized, or replaced, and no new column, serializer version, or digest format is introduced.

**Preservation statement**: R3-A (historical replay integrity; no source reconstruction for a known key; no current-incident freshness comparison on a historical replay), R3-B (trusted actor plus server-derived scope), R3-C (separate blocked-event transaction only after confirmed rollback), R3-D (coordinator-local freshness sentinel, result union, canonical proposal body), R3-E (exact schema recognition, explicit `integrity_check` policy), R3-F (Python 3.10 exception-metadata fallback, `SQLITE_BUSY` versus `SQLITE_LOCKED` semantics, rollback confirmation), R3.1-A (`main.sqlite_master` catalog, capability-probed compatibility, no raised project minimum), R3.1-B (expected-scope binding, `response_reference` boundary), R3.1-C (in-transaction blocked-event FK parent re-query, mandatory actor attribution), R3.2-A (`scope` as the single idempotency scope column), R3.2-B (both index-inspection paths complete and compatible), R3.2-C (validated proposal bound to `expected_scope.resource_scope`), and R3.2-D (every compatibility helper/type contracted) are retained unchanged apart from the two corrections recorded above. All four owner decisions remain **UNAPPROVED** and implementation remains unauthorized.



### 3.14 Round 3.4 source-body identity binding (Resolved)

Round 3.4 is a narrow corrective supplement to the published Round 3.3 document. It does **not** reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, or R3.3-B, and it closes exactly one persisted-integrity gap: Round 3.3 validated each stored source body against its own phase contract and bound the proposal reference to the row, but it never required the three validated bodies to describe the same incident identity and captured incident metadata as the persisted `source_snapshots` row. The normative correction is a new semantic stage D in Section 4.2/4.3 and its insertion into Section 6.3, with Section 3.2/3.7, Section 5.1/5.2/5.3, Sections 6.1/6.2/6.4/6.5, the Section 8 future-test matrix, the Section 9/10/11 statements, and Appendix B updated to match. Round 3.4 adds no API, route, table, column, event literal, dependency, serialization version, or owner decision; no database was opened, no DDL was executed, and no product test was run.

**R3.4-A — Validated source bodies bound to the persisted snapshot identity and captured metadata (Resolved)**

- **Previous defect**: the Round 3.3 checks are necessary but not sufficient. They prove that each stored body is internally hash-consistent, that each legacy digest describes its body, that the bodies' digest fields cross-link to one another, that the persisted format-version and body-hash columns match the proposal's `SourceSnapshotReference.digests`, and that the row matches that reference. They never compare any embedded body field with the row's own incident identity or captured metadata. A body can therefore be replaced by a different incident's body and re-sealed — all three additive body hashes recomputed, every legacy digest recomputed, every cross-link updated, and the aggregate envelope rebuilt — and every Round 3.3 gate still passes. The proposal-to-row check (`proposal.incident_id == srow.incident_id`) binds the proposal to the row, not the embedded bodies, so replay could return a historically plausible but semantically wrong proposal.
- **Resolution**: Section 4.3 gains a distinct mandatory stage **D** between the original phase body validation (C) and the complete reference comparison (E). After parsing and validating all three bodies and after the original legacy digest checks and cross-links pass, the replay validator requires every embedded incident ID (`evidence.incident.incident_id`, `investigation.incident_id`, `remediation_plan.incident_id`) to equal the single persisted `srow.incident_id`; the evidence body's captured `incident.version` and `incident.status` to equal `srow.incident_version` and `srow.incident_status`; every embedded format-version field to equal the corresponding persisted column; and every embedded version to equal the pinned supported constant (`EVIDENCE_FORMAT_VERSION`, `INVESTIGATION_FORMAT_VERSION`, `REMEDIATION_PLAN_FORMAT_VERSION`, all currently `1`). The investigation→evidence and plan→evidence/investigation digest equalities already required by C are restated in D's binding table so the identity contract is complete in one place. The exact comparisons, the enum-representation rule, and the helper contract are in Section 4.3; the algorithm placement is Section 6.3 step 11.
- **Historical replay preserved**: D compares the evidence body's captured `incident.version`/`incident.status` with the persisted snapshot row, never with the current mutable `incidents` row. D reads no `incidents` table, re-reads no current evidence, and reconstructs nothing. A previously valid proposal therefore remains replayable after the live incident changes status, version, or evidence, exactly as R3-A requires.
- **Failure semantics**: any body-to-row identity, captured-metadata, embedded-version, or supported-version mismatch is a persisted-integrity failure. It raises the existing bounded `StoreError`, appends neither `request_idempotency_replay` nor `request_idempotency_conflict`, returns no replay or conflict result, and rolls back under the existing transaction rules. No body is repaired, normalized, rewritten, or re-sealed. No new error code, event literal, table, column, contract field, serializer, dependency, or product behavior is introduced.
- **What this does not claim**: a matching hash chain is an integrity checksum, not authentication. D establishes that the stored bodies are semantically bound to the persisted snapshot identity; it does not prove who produced them and is not a signature or provenance proof.

**Preservation statement**: R3-A, R3-B, R3-C, R3-D, R3-E, R3-F, R3.1-A, R3.1-B, R3.1-C, R3.2-A, R3.2-B, R3.2-C, R3.2-D, R3.3-A, and R3.3-B are retained unchanged apart from the stage relabeling required by the new D stage (the Round 3.3 reference comparison is now E and its aggregate envelope is now F). All four owner decisions remain **UNAPPROVED** and implementation remains unauthorized.



### 3.15 Round 3.5 format-version test feasibility and defensive-validator coverage (Resolved)

Round 3.5 is a narrow documentation correction to the published Round 3.4 document. It does **not** reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, or the R3.4-A design, and it closes exactly one defect class: the Round 3.4 future-test specifications for R3.4-A7 and R3.4-A8 described setups that a normal caller cannot construct — a successfully validated `SourceSnapshotReference`/`SourceSnapshotDigests` and a DDL-valid persisted row both carrying an unsupported format version such as `2`, reaching stage D on an ordinary replay. At pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` that setup is impossible: `SourceSnapshotDigests` types all three format versions `Literal[1]` (`execution_contracts.py:446-448`), and the Section 5.1 DDL carries `CHECK (... = 1)` on all three version columns. The semantic stage-D binding in Section 4.3 remains normative; only the feasibility and labelling of its future tests change. No stage-D rule, replay order, failure semantics, schema, contract, or product behavior is changed, and no product test was run.

**Three validation boundaries (explicit)**:

1. **Normal Pydantic validation** — what the pinned model accepts or rejects on an ordinary parse/validation path. `SourceSnapshotDigests`/`SourceSnapshotReference` (`Literal[1]` version fields) and `RemediationPlan` (all three version fields `Literal[1]`, `schemas.py:727-731`) reject `2` at parse with `ValidationError`. By contrast `IncidentEvidenceBody.evidence_format_version` (`schemas.py:541`) and `InvestigationReport.investigation_format_version`/`evidence_format_version` (`schemas.py:684-686`) are typed `int`, so `2` can pass that field's basic type parsing; the pinned phase validators still reject it before stage D — `investigate()` rejects an unsupported `snapshot.evidence_format_version` before interpreting evidence (`investigation.py:841-844`), and `_validate_investigation()` rejects unsupported investigation/evidence versions (`remediation_planning.py:130-140`).
2. **Database DDL enforcement** — what a valid insert into the exact Section 5.1 `source_snapshots` DDL accepts or rejects. A row with `evidence_format_version = 2` (likewise either other version column) violates its `CHECK (... = 1)` and is rejected; no unsupported row is claimed to have been stored successfully.
3. **Direct defensive-validator testing** — calling `validate_source_body_bindings(srow, bodies)` (Section 4.3 stage D) directly, isolated from normal model parsing and SQL persistence, with deliberately constructed test values. Only this boundary may hand the helper a row/body carrying an unsupported or cross-bound version, in order to prove D independently compares every embedded version with the persisted row **and** with the pinned supported constant (`EVIDENCE_FORMAT_VERSION`, `INVESTIGATION_FORMAT_VERSION`, `REMEDIATION_PLAN_FORMAT_VERSION`, all `1`) and raises the bounded `StoreError` on mismatch.

**`model_construct()` rule (test-fixture only)**: where normal validation would reject a deliberately malformed field (the `Literal[1]` plan/reference fields), a future direct-validator test may build that one test object with Pydantic v2 `model_construct()` so the helper can be exercised in isolation. That bypass is local to the test fixture: it runs no model validator and no phase validator, production code never uses `model_construct()` to create persisted or replayed records, and such a fixture is **not** a valid persisted record, a DDL-valid row, a successfully validated `SourceSnapshotReference`, or a supported deserialization/persistence route. For `int`-typed fields the same direct-helper isolation is achieved by constructing the test copies directly and invoking the helper without first invoking the phase validators (stage C's `_validate_investigation` / `investigate()`); the point of the subcase is precisely that D does not depend on those earlier gates having run.

**What changed**: Section 8 items 136 (R3.4-A7) and 137 (R3.4-A8) are replaced in place by layer-specific subcases — A7a (DDL rejection), A7b (normal Pydantic rejection of a proposal reference), A7c (direct stage-D defensive rejection on a constructed row/body); A8a (investigation `int` fields parse but the pinned phase validator rejects before D), A8b (plan `Literal[1]` fields rejected by normal validation before D), A8c (direct stage-D defensive cross-binding rejection on constructed models). Items 130-135 (R3.4-A1 through A6) and 138-139 (R3.4-A9 valid historical replay after live-incident mutation, and R3.4-A10 fully valid end-to-end replay through A-F) are unchanged in substance and remain the positive-path specifications; the new defensive subcases neither weaken nor replace them. Section 4.3 gains one clarification paragraph stating the direct-helper testing boundary without changing D's contract; Section 6.3's replay order and failure semantics are unchanged and no constructed test fixture becomes part of the production replay algorithm.

**Preservation statement**: R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, and R3.4-A (including stage D, historical replay against captured row metadata rather than current incident state, and persisted-integrity failure semantics) are retained unchanged. Round 3.5 changes no owner-decision status: all four owner decisions remain **UNAPPROVED**, no architecture approval is stated or implied, and implementation remains unauthorized.



### 3.16 Round 3.6 stage-D coverage and DDL isolation (Resolved)

Round 3.6 is a narrow documentation correction to the published Round 3.5 document. It does **not** reopen R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, R3.4-A's semantic body-to-snapshot binding, or Round 3.5's split of R3.4-A7/A8 by validation boundary. It closes exactly two coverage gaps in those already-specified future tests, changing no stage-D rule, DDL constraint, replay order, failure semantics, contract, schema, or product behavior; no database was opened, no DDL was executed, and no product test was run.

**Gap 1 — stage-D per-field coverage (Section 8, R3.4-A8c-1 through R3.4-A8c-5).** Round 3.5's R3.4-A8c exercised `validate_source_body_bindings(srow, bodies)` directly with a body whose embedded version disagreed, but did not require a separate proof for each embedded investigation/plan version field the Section 4.3 D table checks. Round 3.6 requires **five separate direct-helper tests**, each starting from the same fully valid baseline fixture (valid `PersistedSourceSnapshotRow` with all three version columns `1`; valid evidence, investigation, and plan bodies; all incident identities, captured version/status, other embedded versions, and digest cross-links valid), altering **only one field** to `2`, keeping every other binding valid, and asserting the bounded `StoreError`: `InvestigationReport.evidence_format_version` (A8c-1), `InvestigationReport.investigation_format_version` (A8c-2), `RemediationPlan.evidence_format_version` (A8c-3), `RemediationPlan.investigation_format_version` (A8c-4), and `RemediationPlan.remediation_plan_format_version` (A8c-5). Because the persisted row stays at `1`, each altered field disagrees with both its persisted column and its pinned supported constant, so D's rejection is attributable to that single field. The `model_construct()` rule from Round 3.5 is unchanged: it is used only to build the one altered test copy (required for the plan's `Literal[1]` fields; used for the investigation copy solely to invoke the helper without first running stage C's `_validate_investigation()`), remains a test-fixture-local bypass, and is never a production, persistence, or deserialization path. The helper remains pure — passed row/body values only, no database query, current-incident lookup, normalization, or write.

**Gap 2 — DDL per-column isolation (Section 8, R3.4-A7a-1 through R3.4-A7a-3).** Round 3.5's R3.4-A7a required a DDL rejection for a `2` in `evidence_format_version` only. Round 3.6 requires, **for each of the three** `source_snapshots` format-version columns (`evidence_format_version`, `investigation_format_version`, `remediation_plan_format_version`), a paired isolation design: a valid version-1 **control insert** that must succeed, and an otherwise identical insert changing **only that one column to `2`** that the `CHECK (... = 1)` constraint must reject. All other required values, the parent `incidents` row, and every other constraint (incident version/status, 64-character lowercase hexadecimal digest/body-hash shapes, a valid 64-character lowercase hexadecimal `source_snapshot_sha256` value, `captured_at`, `hashes_computed_by = 'server'`, NOT NULL bodies) stay valid and identical between the control and paired test inserts — `source_snapshot_sha256` included, with the identical value in both inserts — so the CHECK on the tested column is the only possible rejection cause. To keep “only that column changes” literally true despite the `snapshot_id` primary key, the control and test inserts run against isolated fixtures (separate fresh databases, or the control rolled back before the test insert) rather than back-to-back in one database under the same key. Each pair is a schema-contract test — not a replay test and not a stage-D test — and no unsupported row is claimed to have been stored.

**Preservation statement**: R3-A through R3-F, R3.1-A through R3.1-C, R3.2-A through R3.2-D, R3.3-A, R3.3-B, R3.4-A, and Round 3.5's validation-boundary rules (including R3.4-A7b/A7c, R3.4-A8a/A8b, and positive-path R3.4-A9/A10) are retained unchanged. Round 3.6 changes no owner-decision status: all four owner decisions remain **UNAPPROVED**, no architecture approval is stated or implied, and implementation remains unauthorized.



---

## 4. Detailed Source Snapshot Storage Format and Hash Derivation



### 4.1 Contract shapes (from `execution_contracts.py`)

- `SourceSnapshotDigests` (immutable, versioned digest set): `evidence_format_version`, `investigation_format_version`, `remediation_plan_format_version`, `evidence_sha256`, `investigation_sha256`, `remediation_plan_sha256`.

- `SourceSnapshotReference` (immutable, server-computed reference): `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, `digests`, `source_snapshot_sha256`, `captured_at`, `hashes_computed_by = "server"`.



### 4.2 How `source_snapshot_sha256` is computed

The one exact envelope (identical in DDL, insertion, and retrieval):



```python

snapshot_hash_envelope = {

    "snapshot_id": snapshot_id,

    "incident_id": incident_id,

    "incident_version": incident_version,

    "incident_status": incident_status,

    "digests": source_snapshot_digests.model_dump(mode="python"),

    "captured_at": captured_at,

    "hashes_computed_by": "server",

    "body_sha256": {

        "evidence_body_sha256": evidence_body_sha256,

        "investigation_body_sha256": investigation_body_sha256,

        "remediation_plan_body_sha256": remediation_plan_body_sha256,

    },

}

source_snapshot_sha256 = canonical_sha256(

    snapshot_hash_envelope,

    record_type="source-snapshot-reference",

    contract_version=1,

)

```



Requirements: `digests` is the complete `SourceSnapshotDigests` (all three format versions and the three original legacy digest fields). `hashes_computed_by` is explicitly `"server"`. The three body hashes use exactly the field names shown. `source_snapshot_sha256` is omitted (self-hash). Do not hand-build the domain prefix or reimplement canonical serialization — use `canonical_sha256()` from `execution_canonical.py`.

**Aggregate-versus-component precedence (R3.3-B)**: matching the aggregate proves only that the envelope is consistent with the values handed to the builder. It proves nothing about whether those values describe the stored bodies or agree with the proposal reference. The envelope is therefore computed in replay **only after** the stored body-hash columns (A), the persisted format-version columns (B), the legacy digest recomputations (C), the R3.4-A semantic body-to-snapshot bindings (D), and the complete reference comparison (E) have each independently passed, and it is built from the persisted projections rather than from literal constants or freshly normalized values. See Section 4.3 for the normative order.



Body-hash encoding: `hashlib.sha256(evidence_body.encode("utf-8")).hexdigest()` (likewise for the other two bodies) over the exact Python `str` bound to SQLite TEXT. Legacy Phase 0.25/0.26/0.27 digest calculations are preserved exactly; these body hashes are additive and this is not the physical page bytes.



### 4.3 Retrieval recomputation (R3.3-B / R3.4-A, normative order)

The checks below are independent gates in this exact order — A, B, C, D (R3.4-A), E, F. Each must pass on its own; a later pass never excuses an earlier failure, and the aggregate envelope is not evidence that its components passed. The first failure raises the existing bounded `StoreError` and writes nothing.

**A — exact stored-body SHA projections.** Read the three body `TEXT` values with the three `*_body_sha256` columns. For each body, compute the additive text-integrity hash over the exact `str` returned by SQLite, encoded as UTF-8:

```python
evidence_body_sha256 = hashlib.sha256(srow.evidence_body.encode("utf-8")).hexdigest()
investigation_body_sha256 = hashlib.sha256(srow.investigation_body.encode("utf-8")).hexdigest()
remediation_plan_body_sha256 = hashlib.sha256(srow.remediation_plan_body.encode("utf-8")).hexdigest()
```

Compare each value with its corresponding persisted column (`evidence_body_sha256`, `investigation_body_sha256`, `remediation_plan_body_sha256`). A mismatch is a persisted-integrity failure. Do **not** parse or reserialize a body first for this additive check: it is a byte-preserving check over the stored TEXT, and it is not a physical-page-byte check.

**B — exact format-version projections.** Read all three persisted columns — `evidence_format_version`, `investigation_format_version`, `remediation_plan_format_version` — and compare each with the corresponding field of the validated proposal's `SourceSnapshotReference.digests` (`digests.evidence_format_version`, `digests.investigation_format_version`, `digests.remediation_plan_format_version`). Never hard-code `1` in replay reconstruction while ignoring the stored projections. The DDL `CHECK (... = 1)` constraints stay useful, but they do not replace these read-time cross-record comparisons; a missing or mismatched version fails closed. B compares the persisted columns only with the proposal reference; whether the embedded bodies carry those same versions, and whether any of them is a supported version, is stage D.

**C — original Phase 0.25–0.27 digest validation.** Parse each stored body against its original phase contract and recompute its legacy digest with that phase's exact pinned serialization/hash semantics (below), then compare the recomputed digest with **both** (1) the corresponding digest column in `source_snapshots` and (2) the same field in the proposal's `SourceSnapshotReference.digests`. Also require the bodies' own embedded cross-links to agree: the `InvestigationReport` body's `evidence_sha256` must equal the recomputed evidence digest, and the `RemediationPlan` body's `evidence_sha256` and `investigation_sha256` must equal the recomputed evidence and investigation digests. These cross-links are the Phase 0.26/0.27 construction invariants (`investigation.py:939-944`, `remediation_planning.py:388-397`), not new contracts. No legacy hash is replaced by ARES-CANONICAL-JSON-V1, no differently normalized body is hashed, and no new serialization version is invented. C proves that each stored body is internally valid and that each digest describes that body; it proves nothing about which incident or captured state the body describes — that is stage D.

| Body | Original contract | Exact pinned legacy digest recomputation |
|---|---|---|
| `evidence_body` | `IncidentEvidenceSnapshot` (`schemas.py:551-558`) | `main.evidence_sha256(snapshot.model_dump(mode="json"))` — public helper (`main.py:730`); its `canonical_evidence_json()` strips the `evidence_sha256` key, then hashes compact sorted UTF-8 JSON with `ensure_ascii=False`. This is exactly the creation-time `evidence_sha256(body.model_dump(mode="json"))` of `IncidentEvidenceBody` (`main.py:1014`), because the stripped key makes the two dumps identical. |
| `investigation_body` | `InvestigationReport` (`schemas.py:675-693`) | Validate with the pinned **private** `remediation_planning._validate_investigation(report)` (`remediation_planning.py:129-164`; checks both format versions, the required/format-valid digests, summary/report gap agreement, and the recomputed hash), then recompute `remediation_planning._sha256(report.model_dump(mode="json", exclude={"investigation_sha256"}))` (`remediation_planning.py:95-101`). This equals the creation-time `investigation._investigation_sha256(report_body)` (`investigation.py:48-59`, called at `investigation.py:951`): both encode the same logical body with `sort_keys=True`, `separators=(",", ":")`, `ensure_ascii=False`, and every leaf of the version-1 schema is a JSON scalar, so `model_dump()` and `model_dump(mode="json")` agree. |
| `remediation_plan_body` | `RemediationPlan` (`schemas.py:724-752`) | `remediation_planning._sha256(plan.model_dump(mode="json", exclude={"remediation_plan_sha256"}))` — **private** helper (`remediation_planning.py:100`), same canonical encoding, exactly the creation-time `_sha256(body)` of `remediation_planning.py:387-403` because that `body` dict has the identical key set and its `steps` are already `model_dump(mode="json")`. There is no existing standalone plan validator, so this recomputation **is** the validator: it must also be compared with `plan.remediation_plan_sha256`. |

Private-helper reuse is explicit: `_validate_investigation` and `_sha256` are private source functions, not public API. A read-only replay validator may call them directly or delegate to them, but must not reimplement a different encoding; import direction (for example, whether the pinned `evidence_sha256` in `main.py` is reached through delegation) is an implementation concern deferred to implementation and does not change these equivalence requirements.

**D — semantic body-to-snapshot identity and captured-metadata binding (R3.4-A).** A, B, and C prove internal consistency, not identity. A body set belonging to a different incident can be re-sealed — all three additive body hashes recomputed, every legacy digest recomputed, every cross-link updated, and the aggregate envelope rebuilt — and still pass A, B, and C. Stage D therefore compares the three validated bodies returned by `validate_stored_source_bodies` with the same persisted `srow`, using these exact comparisons:

| Validated body field | Must equal | Rule |
|---|---|---|
| `bodies.evidence.incident.incident_id` | `srow.incident_id` | Exact `str` equality |
| `bodies.evidence.incident.version` | `srow.incident_version` | Exact `int` equality; **never** the current `incidents.version` |
| `bodies.evidence.incident.status` | `srow.incident_status` | Exact `str` equality under the representation rule below; **never** the current `incidents.status` |
| `bodies.evidence.evidence_format_version` | `srow.evidence_format_version` | Exact `int` equality |
| `bodies.evidence.evidence_format_version` | `EVIDENCE_FORMAT_VERSION` (`1`) | Pinned supported-version check; fails closed even when body, row, and reference agree on an unsupported value |
| `bodies.investigation.incident_id` | `srow.incident_id` | Exact `str` equality |
| `bodies.investigation.evidence_format_version` | `srow.evidence_format_version` | Exact `int` equality |
| `bodies.investigation.evidence_format_version` | `EVIDENCE_FORMAT_VERSION` (`1`) | Pinned supported-version check |
| `bodies.investigation.investigation_format_version` | `srow.investigation_format_version` | Exact `int` equality |
| `bodies.investigation.investigation_format_version` | `INVESTIGATION_FORMAT_VERSION` (`1`) | Pinned supported-version check |
| `bodies.investigation.evidence_sha256` | `bodies.evidence_sha256` (recomputed in C) | Investigation→evidence cross-link already enforced by C; restated here |
| `bodies.remediation_plan.incident_id` | `srow.incident_id` | Exact `str` equality |
| `bodies.remediation_plan.evidence_format_version` | `srow.evidence_format_version` | Exact `int` equality |
| `bodies.remediation_plan.investigation_format_version` | `srow.investigation_format_version` | Exact `int` equality |
| `bodies.remediation_plan.remediation_plan_format_version` | `srow.remediation_plan_format_version` | Exact `int` equality |
| the three plan version fields | `EVIDENCE_FORMAT_VERSION` / `INVESTIGATION_FORMAT_VERSION` / `REMEDIATION_PLAN_FORMAT_VERSION` (all `1`) | Pinned supported-version check; the model also types them `Literal[1]`, so parse rejects other values first, but D still asserts the constants and never relies on that parse side effect |
| `bodies.remediation_plan.evidence_sha256` | `bodies.evidence_sha256` (recomputed in C) | Plan→evidence cross-link already enforced by C; restated here |
| `bodies.remediation_plan.investigation_sha256` | `bodies.investigation_sha256` (recomputed in C) | Plan→investigation cross-link already enforced by C; restated here |

**Status representation (exact, no coercion).** `IncidentStatus` is `Literal["OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED"]` (`schemas.py:34`), which is a plain runtime `str`, and the SQLite column is `TEXT`. The comparison is therefore the direct `bodies.evidence.incident.status == srow.incident_status` — one literal-valued string against one TEXT value. `str(...)` would be an identity on this type but is not used; there is no `casefold()`, `lower()`, whitespace trimming, enum re-construction, or defaulting. The persisted TEXT must itself be one of the four literal values; a value outside that set fails closed and is never coerced into a valid status.

**Why the version checks are not redundant.** `IncidentEvidenceBody.evidence_format_version` and `InvestigationReport.investigation_format_version`/`evidence_format_version` are typed `int` (`schemas.py:541`, `schemas.py:684-686`), so an unsupported value parses successfully; the explicit constants in D are the normative gate that a body, row, and reference consistently set to an unsupported value must fail. Per Round 3.5, that consistently-unsupported case is not constructible through normal validation or a DDL-valid insert (the reference fields are `Literal[1]` and the version columns carry `CHECK (... = 1)`); it is exercised only as a direct `validate_source_body_bindings()` defensive-validator test on constructed values (Section 8, R3.4-A7c/R3.4-A8c), never as a claim that an ordinary replay reaches D carrying it. The three `RemediationPlan` version fields are `Literal[1]` (`schemas.py:727-731`), so the model rejects other values at parse; D still asserts the constants so the rule does not depend on a parse side effect.

**No current-state read.** D reads only `srow` and the validated bodies. It performs no `incidents` query, no current-evidence read, and no source reconstruction, and it never compares captured metadata with the incident's current version/status. Historical replay after a live incident mutation therefore remains valid (R3-A).

**Failure semantics for D.** Any mismatch in the table above is a persisted-integrity failure: the existing bounded `StoreError` is raised, neither audit event is appended, no result is returned, the transaction rolls back, and no body is repaired, normalized, or re-sealed. A different-payload conflict remains reachable only after D — and the rest of A–F — has passed.

**E — complete source-reference projection comparison.** After A, B, C, and D pass, compare **every** field of the validated proposal's `SourceSnapshotReference` against its stored row: `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, all three format versions, all three legacy digest fields, `source_snapshot_sha256`, `captured_at` (compared through `format_canonical_timestamp`), and `hashes_computed_by`. The three `*_body_sha256` projections were already proven to describe the exact retrieved bodies in A and are not part of the reference model. Any reference-to-row mismatch fails closed.

**F — aggregate envelope, only now.** Build the exact Section 4.2 envelope from the A–D-proven components (persisted versions, persisted legacy digests, and the body hashes recomputed in A) and recompute it with `canonical_sha256(..., record_type="source-snapshot-reference", contract_version=1)`. Compare with the stored `source_snapshot_sha256` and with the reference's own `source_snapshot_sha256`; reject any mismatch. Building the aggregate before A–D passed, or feeding it literal `1` versions instead of the stored projections, is prohibited.

**Failure semantics.** The retrieval validator fails closed on an additive body-hash column that differs from the recomputed exact-text hash; any missing, unsupported, or mismatched source format version; any legacy digest that fails the original phase-specific body validation; any body cross-link disagreement; any body-to-row incident identity, captured incident version/status, or embedded-version mismatch; any unsupported embedded format version; any reference-to-row projection mismatch; any aggregate-envelope mismatch; and any malformed source body or unsupported body format. It never silently repairs, reserializes, normalizes, replaces, or prefers one representation over another, and it never compares a historically valid snapshot with the incident's current mutable version/status.

**Helper contracts (R3.3-B / R3.4-A).** The replay path uses exactly one source-row reader, one body validator, and one identity-binding validator.

```python
class PersistedSourceSnapshotRow(NamedTuple):
    # Field names are exactly the Section 5.1 DDL columns, in DDL order. No attribute is renamed.
    snapshot_id: str
    incident_id: str
    incident_version: int
    incident_status: str
    evidence_format_version: int
    investigation_format_version: int
    remediation_plan_format_version: int
    evidence_body: str
    investigation_body: str
    remediation_plan_body: str
    evidence_sha256: str
    investigation_sha256: str
    remediation_plan_sha256: str
    evidence_body_sha256: str
    investigation_body_sha256: str
    remediation_plan_body_sha256: str
    source_snapshot_sha256: str
    captured_at: str
    hashes_computed_by: str

class ValidatedSourceBodies(NamedTuple):
    evidence: IncidentEvidenceSnapshot
    investigation: InvestigationReport
    remediation_plan: RemediationPlan
    evidence_sha256: str
    investigation_sha256: str
    remediation_plan_sha256: str

def query_source_snapshot(connection, snapshot_id: str) -> PersistedSourceSnapshotRow | None:
    # One read-only SELECT naming the 19 DDL columns above in that documented order, bound by
    # :sid, inside the caller's already-open transaction. No alias, no positional drift.
    ...

def build_source_snapshot_envelope(
    *, snapshot_id, incident_id, incident_version, incident_status,
    evidence_format_version, investigation_format_version, remediation_plan_format_version,
    evidence_sha256, investigation_sha256, remediation_plan_sha256,
    evidence_body_sha256, investigation_body_sha256, remediation_plan_body_sha256,
    captured_at, hashes_computed_by,
) -> dict:
    # Pure constructor of the exact Section 4.2 `snapshot_hash_envelope` dict. Performs no
    # hashing, no coercion, no defaulting, and no normalization: every value is passed in
    # explicitly from the persisted row or from a hash recomputed in A. The caller hashes it.
    ...

def validate_stored_source_bodies(srow: PersistedSourceSnapshotRow) -> ValidatedSourceBodies:
    # Implements C only: validates each body against its original phase contract, recomputes its
    # legacy digest, and checks the body cross-links. Returns the validated bodies and digests.
    # Does NOT implement D: it derives nothing from srow's incident identity or captured metadata
    # and compares nothing with the proposal. Raises StoreError on any failure; performs no write,
    # no repair, and no normalization.
    ...

def validate_source_body_bindings(
    srow: PersistedSourceSnapshotRow,
    bodies: ValidatedSourceBodies,
) -> None:
    # Implements D only: every comparison in the Section 4.3 D table, plus the pinned
    # supported-version constants. Purely compares validated model fields with the persisted
    # row. Reads no database row, reconstructs nothing, coerces nothing, defaults nothing,
    # writes nothing, and repairs nothing. Raises StoreError on any mismatch.
    ...
```

`validate_stored_source_bodies` derives nothing from the proposal: it proves that each stored body is internally valid and that each digest describes that body. The proposal reference is compared separately (B and E), which is what makes those checks independent rather than mutually corroborating.

`validate_source_body_bindings` implements D only. It is called after C, consumes the models and recomputed digests returned by `validate_stored_source_bodies`, and derives nothing from the proposal: it binds the bodies to the persisted snapshot row, while B/E bind the persisted row to the proposal reference. That separation is deliberate — a single helper comparing body fields against the proposal would make two mutually corroborating objects look like independent evidence.

**Direct defensive-validator testing boundary (Round 3.5 clarification; D's contract unchanged).** In the production replay path above, D consumes only the bodies that stage C already parsed and validated, against a row read from a DDL-valid insert and a proposal reference that passed normal model validation — so a normally validated `SourceSnapshotDigests`/`SourceSnapshotReference` and a DDL-valid row cannot carry an unsupported version such as `2` (the reference fields are `Literal[1]` and the Section 5.1 version columns carry `CHECK (... = 1)`). A future unit test may nevertheless invoke `validate_source_body_bindings(srow, bodies)` **directly**, isolated from stages A-C/E/F, normal parsing, phase validators, and SQL persistence, with a deliberately constructed `PersistedSourceSnapshotRow` and `ValidatedSourceBodies` (using Pydantic v2 `model_construct()` only for a field normal validation would reject, e.g. a `Literal[1]` version) in order to prove that D *independently* rejects an unsupported or cross-bound embedded version even when the constructed row/body values are otherwise made consistent. Such a fixture is a test-only construction: it is not a DDL-valid persisted record, not a successfully validated reference, and not a production creation/deserialization path, and no production replay step is added or altered to accommodate it. The helper's contract is unchanged and remains pure: it reads only the passed row/body values, performs no database query, no current-incident lookup, no normalization, and no write.



### 4.4 `SourceHashClaim` (client-supplied, never authoritative)

- `incident_id: Identifier`

- `evidence_sha256: Sha256Hex \| None = None`

- `investigation_sha256: Sha256Hex \| None = None`

- `remediation_plan_sha256: Sha256Hex \| None = None`

- `claim_source: Literal["client"] = "client"`

- Must carry at least one digest field.

- Compared with server values only via `hash_claim_conflicts()` after server reconstruction. A non-empty conflict result is treated as a fail-closed conflict.



---

## 5. Authoritative SQLite DDL for the Four Additive Tables



All four tables are **additive**; they do not replace `telemetry_observations`, `incidents`, `alerts`, `incident_events`. The statements below are the authoritative DDL. Column tables that follow each block are subordinate to it and identical to it. Static review only in this task: **no DDL was executed and no database was opened.**



Shared rules: SQLite-native SQL only; every SHA-256 TEXT column carries its own column-specific `CHECK (length(col) = 64 AND col NOT GLOB '*[^0-9a-f]*')` plus `NOT NULL` separately; no `REGEXP`/`MATCH`; all audit FKs `ON DELETE RESTRICT` (no `SET NULL`/`CASCADE`); no polymorphic FK; an index on every FK child column; no invented body-size caps (bounds, where they exist, are the `execution_contracts.py` limits); no redundant `UNIQUE` beyond the primary key. The DDL uses `json_valid()`: SQLite includes JSON functions by default from 3.38.0 but builds may omit them via `SQLITE_OMIT_JSON`, so the migration probes `SELECT json_valid('{}')` before any DDL and fails closed if unavailable (Section 3.8). This task does not authorize running that probe against a project database.



### 5.1 `source_snapshots`



```sql

CREATE TABLE IF NOT EXISTS source_snapshots (

    snapshot_id TEXT PRIMARY KEY NOT NULL,

    incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,

    incident_version INTEGER NOT NULL CHECK (incident_version >= 0 AND incident_version <= 9007199254740992),

    incident_status TEXT NOT NULL CHECK (incident_status IN ('OPEN', 'INVESTIGATING', 'ESCALATED', 'RESOLVED')),

    evidence_format_version INTEGER NOT NULL CHECK (evidence_format_version = 1),

    investigation_format_version INTEGER NOT NULL CHECK (investigation_format_version = 1),

    remediation_plan_format_version INTEGER NOT NULL CHECK (remediation_plan_format_version = 1),

    evidence_body TEXT NOT NULL,

    investigation_body TEXT NOT NULL,

    remediation_plan_body TEXT NOT NULL,

    evidence_sha256 TEXT NOT NULL CHECK (length(evidence_sha256) = 64 AND evidence_sha256 NOT GLOB '*[^0-9a-f]*'),

    investigation_sha256 TEXT NOT NULL CHECK (length(investigation_sha256) = 64 AND investigation_sha256 NOT GLOB '*[^0-9a-f]*'),

    remediation_plan_sha256 TEXT NOT NULL CHECK (length(remediation_plan_sha256) = 64 AND remediation_plan_sha256 NOT GLOB '*[^0-9a-f]*'),

    evidence_body_sha256 TEXT NOT NULL CHECK (length(evidence_body_sha256) = 64 AND evidence_body_sha256 NOT GLOB '*[^0-9a-f]*'),

    investigation_body_sha256 TEXT NOT NULL CHECK (length(investigation_body_sha256) = 64 AND investigation_body_sha256 NOT GLOB '*[^0-9a-f]*'),

    remediation_plan_body_sha256 TEXT NOT NULL CHECK (length(remediation_plan_body_sha256) = 64 AND remediation_plan_body_sha256 NOT GLOB '*[^0-9a-f]*'),

    source_snapshot_sha256 TEXT NOT NULL CHECK (length(source_snapshot_sha256) = 64 AND source_snapshot_sha256 NOT GLOB '*[^0-9a-f]*'),

    captured_at TEXT NOT NULL,

    hashes_computed_by TEXT NOT NULL DEFAULT 'server' CHECK (hashes_computed_by = 'server')

);

CREATE INDEX IF NOT EXISTS idx_source_snapshots_incident ON source_snapshots (incident_id);

```



`incident_id` is required in `SourceSnapshotReference` and is NOT NULL here; it is never nullable. No `UNIQUE(incident_id, incident_version)` (snapshots may differ while version is unchanged); identity is `snapshot_id` only (the PK already ensures uniqueness — no redundant `UNIQUE(snapshot_id)`). The three `*_body_sha256` columns are exactly the `body_sha256` members of the Section 4.2 envelope.

**Source-row projection contract (R3.3-B / R3.4-A).** The replay read selects the complete row, by name, in this documented DDL order, and binds it to `PersistedSourceSnapshotRow` (defined in Section 4.3) so no positional index can shift silently. The DDL is unchanged by Round 3.3 and Round 3.4: this is a read-validation correction, not a request for new columns. Each persisted format-version column is tied both to the proposal reference (stage B) and to the embedded body's own version field plus the pinned supported constant (stage D).

| SQL column | Authoritative value | Exact read-time comparison |
|---|---|---|
| `snapshot_id` | `SourceSnapshotReference.snapshot_id` | Exact string equality; also the `WHERE` key |
| `incident_id` | `SourceSnapshotReference.incident_id` | Exact string equality; also `OperationProposal.incident_id`; also all three embedded bodies' `incident_id` (D) |
| `incident_version` | `SourceSnapshotReference.incident_version` | Exact integer equality with `evidence.incident.version` (D); **never** compared with the incident's current version |
| `incident_status` | `SourceSnapshotReference.incident_status` | Exact string equality with the reference's `IncidentStatus` literal and with `evidence.incident.status` (D); **never** compared with the incident's current status |
| `evidence_format_version` | `digests.evidence_format_version` | Exact equality with the reference (B), with `evidence.evidence_format_version` (D), and with `EVIDENCE_FORMAT_VERSION` (D); never assumed `1` |
| `investigation_format_version` | `digests.investigation_format_version` | Exact equality with the reference (B), with `investigation.investigation_format_version` (D), and with `INVESTIGATION_FORMAT_VERSION` (D); never assumed `1` |
| `remediation_plan_format_version` | `digests.remediation_plan_format_version` | Exact equality with the reference (B), with `remediation_plan.remediation_plan_format_version` (D), and with `REMEDIATION_PLAN_FORMAT_VERSION` (D); never assumed `1` |
| `evidence_body` | Phase 0.25 body text | Additive UTF-8 hash vs `evidence_body_sha256` (A), legacy digest validation (C), then semantic body-to-row binding (D) |
| `investigation_body` | Phase 0.26 body text | Additive UTF-8 hash vs `investigation_body_sha256` (A), legacy digest validation (C), then semantic body-to-row binding (D) |
| `remediation_plan_body` | Phase 0.27 body text | Additive UTF-8 hash vs `remediation_plan_body_sha256` (A), legacy digest validation (C), then semantic body-to-row binding (D) |
| `evidence_sha256` | `digests.evidence_sha256` | Exact equality, and recomputed Phase 0.25 digest |
| `investigation_sha256` | `digests.investigation_sha256` | Exact equality, and recomputed Phase 0.26 digest |
| `remediation_plan_sha256` | `digests.remediation_plan_sha256` | Exact equality, and recomputed Phase 0.27 digest |
| `evidence_body_sha256` | additive hash of `evidence_body` | Exact equality with `hashlib.sha256(evidence_body.encode("utf-8")).hexdigest()` |
| `investigation_body_sha256` | additive hash of `investigation_body` | Exact equality with `hashlib.sha256(investigation_body.encode("utf-8")).hexdigest()` |
| `remediation_plan_body_sha256` | additive hash of `remediation_plan_body` | Exact equality with `hashlib.sha256(remediation_plan_body.encode("utf-8")).hexdigest()` |
| `source_snapshot_sha256` | `SourceSnapshotReference.source_snapshot_sha256` | Exact equality, and recomputed Section 4.2 aggregate (only after the rows above pass) |
| `captured_at` | `SourceSnapshotReference.captured_at` | Exact equality with `format_canonical_timestamp(ref.captured_at)`; no implicit coercion |
| `hashes_computed_by` | `SourceSnapshotReference.hashes_computed_by` | Exact equality with `"server"` |

**Read rule:** one read-only `query_source_snapshot(connection, snapshot_id)` call, inside the caller's already-open transaction, selecting these 19 columns under their exact names in this order. No alias, no `SELECT *`, no partial projection, and no second source-row reader. Missing row, malformed body, failing body hash, failing legacy digest, body-to-row identity or captured-metadata mismatch, unsupported embedded version, version mismatch, reference mismatch, or envelope mismatch is rejected as the bounded `StoreError`; nothing is repaired or preferred. Stages B/D bind the version columns in both directions (reference and embedded body) and against the pinned supported constants; neither direction may be skipped.



### 5.2 `operation_proposals`



**Proposal-sha256 self-exclusion (Remediation E)**: The `proposal_sha256` is verified by the existing model validator, which recomputes the canonical hash **excluding `proposal_sha256` itself**; do not describe it as a hash over every field without this exception. The database column `proposal_sha256` is the exact contract field name, not a hash over every field including itself. This ensures `proposal_sha256 does not match` a hash computed without the self-exclusion strip, and `excluding proposal_sha256` is the explicit design choice.

```sql

CREATE TABLE IF NOT EXISTS operation_proposals (

    proposal_id TEXT PRIMARY KEY NOT NULL,

    incident_id TEXT NOT NULL REFERENCES incidents(incident_id) ON DELETE RESTRICT,

    proposal_sha256 TEXT NOT NULL CHECK (length(proposal_sha256) = 64 AND proposal_sha256 NOT GLOB '*[^0-9a-f]*'),

    proposal_body TEXT NOT NULL,

    source_snapshot_id TEXT NOT NULL REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT,

    created_at TEXT NOT NULL

);

CREATE INDEX IF NOT EXISTS idx_operation_proposals_incident ON operation_proposals (incident_id);

CREATE INDEX IF NOT EXISTS idx_operation_proposals_snapshot ON operation_proposals (source_snapshot_id);

```



`proposal_body` is the complete canonical `OperationProposal` (full nested `OperationIntent`, source reference, timestamp, `proposal_sha256`). No lifecycle fields: `ProposalLifecycleState` stays a separate contract and its persistence is deferred. On read: reconstruct/Pydantic-validate the full proposal, recompute `proposal_sha256`, verify `proposal.incident_id == proposal.source_snapshot.incident_id`, and verify source-row identity/agreement, including the full Section 4.3 A–F chain and the R3.4-A body-to-row semantic bindings.

### 5.2 Proposal SQL-projection inventory (Remediation D)

| SQL projection | Authoritative value | Exact read-time comparison |
|---|---|---|
| `proposal_id` | `OperationProposal.proposal_id` | Exact string equality |
| `incident_id` | `OperationProposal.incident_id` | Exact string equality; also require `proposal.source_snapshot.incident_id == proposal.incident_id` |
| `proposal_sha256` | `OperationProposal.proposal_sha256` | Exact equality, and Pydantic model validator recomputation using `canonical_contract_sha256(..., record_type="operation-proposal", exclude=("proposal_sha256",))` — the hash excludes `proposal_sha256` itself |
| `proposal_body` | Whole validated `OperationProposal` | Parse with `OperationProposal.model_validate_json(...)`. Recompute canonical serialization using `canonical_json_body` over the fully validated model dump (defaults materialized). Require **unconditional** exact stored-body equality: `canonical_json_body(proposal.model_dump(mode="python")) == row["proposal_body"]`. |
| `source_snapshot_id` | `OperationProposal.source_snapshot.snapshot_id` | Exact string equality; the referenced source row must exist and must match all `SourceSnapshotReference` fields |
| `created_at` | `OperationProposal.created_at` | Exact string equality with `format_canonical_timestamp(proposal.created_at)`; do not invent a timestamp formatter or permit implicit timezone/string coercion |

**Write rule:** Construct a fully validated/sealed `OperationProposal`; serialize the complete model including materialized defaults with `canonical_json_body(model.model_dump(mode="python"))`; populate every SQL projection only from that same sealed model; ensure the row is inserted once and treated immutable. Do not build projection values from separate unvalidated request fields.

**Read rule:** Fetch all projections and body in one coherent transaction; `OperationProposal.model_validate_json(proposal_body)`. Rely on its validator to recompute the proposal hash while excluding `proposal_sha256`. Compute canonical serialization from the validated model and compare it **unconditionally** with stored `proposal_body` (`canonical_json_body(proposal.model_dump(mode="python")) == row["proposal_body"]`). Derive each projection from the validated model and compare exactly, including no implicit string/date coercion and no NULL substitutions. Verify source row identity and hashes as R2-A specifies, and complete the Section 4.3 A–F source validation including the R3.4-A semantic binding. The validated `proposal.intent` is the **only** permitted input to the R3.3-A idempotency payload binding: the stored `request_payload_sha256` must equal `canonical_contract_sha256(proposal.intent, record_type="request-payload")`, recomputed from this fully validated model, before any replay or payload-conflict classification.

Reject malformed body, invalid hash, canonical-body mismatch, projection mismatch, missing snapshot, or proposal/snapshot cross-reference mismatch. Never silently repair, prefer one representation, or return a partial object.

### 5.3 `request_idempotency`



```sql

CREATE TABLE IF NOT EXISTS request_idempotency (

    idempotency_key_sha256 TEXT PRIMARY KEY NOT NULL CHECK (length(idempotency_key_sha256) = 64 AND idempotency_key_sha256 NOT GLOB '*[^0-9a-f]*'),

    scope TEXT NOT NULL,

    request_payload_sha256 TEXT NOT NULL CHECK (length(request_payload_sha256) = 64 AND request_payload_sha256 NOT GLOB '*[^0-9a-f]*'),

    linked_resource_type TEXT NOT NULL CHECK (linked_resource_type = 'proposal'),

    linked_resource_id TEXT NOT NULL REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT,

    response_reference TEXT NOT NULL,

    created_at TEXT NOT NULL,

    status TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'TOMBSTONE')),

    tombstoned_at TEXT,

    CHECK ((status = 'ACTIVE' AND tombstoned_at IS NULL) OR (status = 'TOMBSTONE' AND tombstoned_at IS NOT NULL))

);

CREATE INDEX IF NOT EXISTS idx_request_idempotency_linked ON request_idempotency (linked_resource_id);

```



`scope` is the serialized `RequestIdempotencyScope`, Pydantic-validated on read (`RequestIdempotencyRecord`). Phase 0.28.2 creates proposal links only, so `linked_resource_type` is constrained to `'proposal'` and the concrete proposal FK is valid (not polymorphic). Retention consistency: Phase 0.28.2 performs no idempotency GC and does not delete proposals; the `ON DELETE RESTRICT` FK means a referenced proposal cannot be deleted while referenced. This phase does not simultaneously delete a proposal and leave a tombstone; future compaction/deletion is a deferred owner decision. Note: a `CHECK` that evaluates to NULL is not a violation in SQLite, so `NOT NULL` is stated separately where required; CHECKs are not a substitute for Pydantic validation on read. No `expires_at` column (the contract has none).



**SQL ↔ contract mapping for `request_idempotency` (R3.2-A, normative).** There is exactly one storage column for the scope value — the DDL column `scope` — and exactly one contract field it maps to, `RequestIdempotencyRecord.scope`. No `scope_json` column exists in the Section 5.3 DDL, none is created by any migration statement, and no query, projection, row attribute, or helper may reference `scope_json`, aliased or otherwise. The fast pre-check never reads the scope value at all: it asks only whether the key exists.

| SQL column (Section 5.3 DDL) | `RequestIdempotencyRecord` field | Write rule | Read rule |
|---|---|---|---|
| `idempotency_key_sha256` | `idempotency_key_sha256` | Existing `request_idempotency_key_sha256(raw_key, scope)` hex digest | Exact string equality with the looked-up PK |
| `scope` | `scope` (`RequestIdempotencyScope`) | `canonical_json_body(scope.model_dump(mode="python"))` from the validated scope | `RequestIdempotencyScope.model_validate_json(row.scope)` |
| `request_payload_sha256` | `request_payload_sha256` | `canonical_contract_sha256(intent, record_type="request-payload")` | Exact string equality with the incoming request value, reached **only after** the stored value is proven equal to `canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")` for the linked proposal (R3.3-A) |
| `linked_resource_type` | `linked_resource_type` | Constant `"proposal"` for this phase | Exact equality with `"proposal"` |
| `linked_resource_id` | `linked_resource_id` | `OperationProposal.proposal_id` of the sealed proposal | Exact equality with the validated proposal's `proposal_id` |
| `response_reference` | `response_reference` | Bounded text produced on the creation path; no encoding | `BoundedText` field constraints only; returned unchanged |
| `created_at` | `created_at` | `format_canonical_timestamp(now)` | Exact string equality |
| `status` | `status` | `"ACTIVE"` (Phase 0.28.2 creates no tombstones) | Exact equality with the `RequestIdempotencyRecord.status` literal |
| `tombstoned_at` | `tombstoned_at` | `NULL` | Exact equality including `NULL` |

**Write helper contract — `insert_idempotency_record(connection, key_sha256, scope, request_payload_sha256, proposal_id, response_reference, now) -> None`:** performs exactly one `INSERT INTO request_idempotency (idempotency_key_sha256, scope, request_payload_sha256, linked_resource_type, linked_resource_id, response_reference, created_at, status, tombstoned_at) VALUES (:k, :scope, :payload, 'proposal', :pid, :ref, :created_at, 'ACTIVE', NULL)` using **named bind parameters** and the exact DDL column names above. It opens no transaction (the caller owns the sole `BEGIN IMMEDIATE`), never updates or replaces an existing row, and raises the existing bounded `StoreError` on a storage/constraint failure rather than retrying or repairing. The `:scope` bind value is the canonical JSON text defined in the table above; no separate serialization exists on any other path.

**Read helper contract — `query_idempotency_record(connection, key_sha256)`:** defined normatively in Section 6.3 (locked re-read). It selects the DDL column `scope` under that exact name, exposes it as `row.scope`, and performs no alias, rename, or attribute translation; every replay validates that value with `RequestIdempotencyScope.model_validate_json(row.scope)`.

**Payload-hash linkage (R3.3-A, normative).** `request_payload_sha256` is not only a fingerprint of the incoming request: for an ACTIVE row it must describe the exact intent inside the proposal named by `linked_resource_id`. The replay path therefore recomputes `canonical_contract_sha256(proposal.intent, record_type="request-payload")` from the fully validated `OperationProposal` and requires it to equal the persisted column before classifying the request — and only after the linked source chain has passed the complete Section 4.3 A–F validation, including the R3.4-A body-to-row semantic bindings. A row whose stored payload hash belongs to a different intent than its linked proposal is a persisted-integrity failure, not a conflict, and is never replayed. Because `linked_resource_id` is the FK to `operation_proposals(proposal_id)` and no update path exists, the binding is stable for the lifetime of the row.



### 5.4 `execution_audit_events`



`event_body` is the authoritative complete canonical serialized `AuditEvent`. The remaining optional provenance fields live only in `event_body`; they are **not** separate SQL columns in this projection design (Section 3.4 is corrected to match).



```sql

CREATE TABLE IF NOT EXISTS execution_audit_events (

    event_id TEXT PRIMARY KEY NOT NULL,

    event_type TEXT NOT NULL CHECK (event_type IN ('proposal_created', 'proposal_blocked', 'source_snapshot_reconstructed', 'source_snapshot_validated', 'request_idempotency_replay', 'request_idempotency_conflict')),

    occurred_at TEXT NOT NULL,

    actor TEXT CHECK (actor IS NULL OR json_valid(actor)),

    incident_id TEXT REFERENCES incidents(incident_id) ON DELETE RESTRICT,

    proposal_id TEXT REFERENCES operation_proposals(proposal_id) ON DELETE RESTRICT,

    source_snapshot_id TEXT REFERENCES source_snapshots(snapshot_id) ON DELETE RESTRICT,

    request_idempotency_key_sha256 TEXT REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE RESTRICT,

    details TEXT NOT NULL,

    event_sha256 TEXT NOT NULL CHECK (length(event_sha256) = 64 AND event_sha256 NOT GLOB '*[^0-9a-f]*'),

    event_body TEXT NOT NULL

);

CREATE INDEX IF NOT EXISTS idx_execution_audit_events_incident ON execution_audit_events (incident_id);

CREATE INDEX IF NOT EXISTS idx_execution_audit_events_proposal ON execution_audit_events (proposal_id);

CREATE INDEX IF NOT EXISTS idx_execution_audit_events_snapshot ON execution_audit_events (source_snapshot_id);

CREATE INDEX IF NOT EXISTS idx_execution_audit_events_request_key ON execution_audit_events (request_idempotency_key_sha256);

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

```



`actor` and `incident_id` are nullable per `AuditEvent`. `event_type` uses the exact existing literals emitted in Phase 0.28.2 only (the full 43-value `AuditEventType` is at `execution_contracts.py:264`; approval/dispatch/recovery events are not invented here). `details` is the canonical JSON projection of the sorted model `details` tuple: bounded lowercase keys (`AuditDetailKey`, no sensitive tokens), scalar `AuditDetailValue`s, sorted without duplicates. `request_idempotency_key_sha256` is the exact contract projection name; it FK-references the request table PK `idempotency_key_sha256`. **ON DELETE RESTRICT only** on every audit FK — no `SET NULL`, no `CASCADE`. The triggers enforce application/storage append-only intent only; they are not protection against a privileged actor rewriting the DB file/schema, and `event_sha256` is an integrity checksum, not tamper-proof evidence.



**Write path:** build the event with `seal_audit_event(...)` (existing `AuditEventType` values only; helper sorts/materializes `details`, computes `event_sha256` with record type `execution-audit-event`); serialize the complete sealed model with the canonical JSON helper into `event_body`; populate projections from the same sealed model (exact canonical serialization for nested `actor`/`details`); insert within the same transaction as the associated record.



**Read path:** read `event_body` and all projections; parse with `AuditEvent.model_validate_json(...)` (model validator recomputes/checks `event_sha256` and provenance pairs); derive expected values for every projection from the validated body and compare exact equality (including `None` vs non-`None`); compare `actor`/`details` using the exact canonical serialization, not lossy/dict equality; reject parse errors, Pydantic errors, hash mismatch, or any projection/body mismatch — never prefer one side or repair on read.



**Projection inventory** (matches the DDL exactly; every other `AuditEvent` field is stored only in `event_body`):



| SQL projection | Authoritative `AuditEvent` field | Exact comparison rule |

|---|---|---|

| `event_id` | `event_id` | Exact string equality |

| `event_type` | `event_type` | Exact string equality |

| `occurred_at` | `occurred_at` | Exact canonical timestamp string equality |

| `actor` | `actor` | Exact canonical JSON serialization, or both NULL |

| `incident_id` | `incident_id` | Exact equality incl. NULL |

| `proposal_id` | `proposal_id` | Exact equality incl. NULL |

| `source_snapshot_id` | `source_snapshot_id` | Exact equality incl. NULL |

| `request_idempotency_key_sha256` | `request_idempotency_key_sha256` | Exact equality incl. NULL |

| `details` | `details` | Exact canonical serialization of sorted tuple |

| `event_sha256` | `event_sha256` | Exact equality + model-validator recomputation |

| `event_body` | whole model | `model_validate_json` round-trip (authoritative) |



---

## 6. Precise Request-Idempotency Flow



Derived from `request_idempotency_key_sha256()` and `canonical_contract_sha256()` in `execution_contracts.py` / `execution_canonical.py` at baseline `37e4dbd…`. The normalized request intent is the existing typed `OperationIntent` (Section 3.5); there is no undefined `normalized_request_intent` variable and no partial dict. The actor is a trusted internal `ActorContext` parameter — client-supplied identity is never trusted (owner decision 2, Option A recorded).



### 6.1 Exact hash calls



```python

key_sha256 = request_idempotency_key_sha256(raw_key=raw_key, scope=scope)

request_payload_sha256 = canonical_contract_sha256(intent, record_type="request-payload")

```



`request_idempotency_key_sha256(*, raw_key, scope)` is keyword-only and hashes raw key + `RequestIdempotencyScope` (`actor_id`, `request_operation`, `resource_scope`) only — never the payload. The raw key must never be persisted, logged, traced, returned, or copied into audit details. `canonical_contract_sha256(model, *, record_type, exclude=())` derives `contract_version` from the validated model; do not pass `contract_version=`. Key and payload hashes are independent; never combine them.

**Persisted payload binding (R3.3-A, normative)**: the same helper, called as `canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")`, is also the replay-time re-derivation of the stored `request_payload_sha256`. The stored value must equal this recomputation for the linked proposal before any replay or conflict decision, and only after the complete Section 4.3 A–F source validation including the R3.4-A semantic binding has passed. No alternate record type, partial intent dict, or additional fields are used for this binding.



### 6.2 Result types (replay ≠ conflict ≠ creation)

```python
class ProposalCreatedResult:
    proposal_id: str; response_reference: str

class ProposalReplayResult:
    proposal_id: str; response_reference: str

class IdempotencyConflictResult:
    code: str = "IDEMPOTENCY_KEY_REUSED_WITH_DIFFERENT_REQUEST"; status: int = 409

class ProposalBlockedResult:  # coordinator-local pseudotype for §6.3 B1-5 blocked-path return
    status: str = "blocked"
    detail: str = "creation freshness mismatch; creation transaction rolled back; separate proposal_blocked event committed"

ProposalRequestResult = (
    ProposalCreatedResult
    | ProposalReplayResult
    | IdempotencyConflictResult
    | ProposalBlockedResult
)
```

This is illustrative design pseudocode only. Do not add a stable HTTP status, response body, public API contract, or invented ExecutionErrorCode for blocked freshness. Keep the existing conflict status/code only if already explicitly described and supported.

Same scope/key/same payload → `ProposalReplayResult` (original proposal). Same scope/key/different payload → `IdempotencyConflictResult`. A conflict never returns the existing proposal ID in a success-shaped result. Both classifications are reached **only after** the persisted record-to-proposal payload binding (R3.3-A) and the complete stored-source validation A–F — R3.3-B plus the R3.4-A semantic body-to-snapshot bindings — have passed; a corrupt row or chain fails closed instead of being classified as either.



**Scope-actor binding enforcement (Remediation C)**: `scope.actor_id` must exactly equal `actor.actor_id`; mismatch is rejected before looking up or mutating an idempotency record. The coordinator validates actor/scope agreement before either lookup path. A mismatch is rejected with a deterministic error and may warrant an audit event; if the addendum does not include a suitable event type, it is called out as a separate owner/design question. Do not accept a mismatch and "fix it" silently by overwriting either field.

**Scope derivation and trust boundary (Remediation B)**: The coordinator derives scope internally from a trusted internal `ActorContext` and a server-resolved incident identifier. The derivation order and trust checks are:

1. **actor_id** is obtained exclusively from the trusted internal `ActorContext.actor_id`. The actor is never supplied by the client or derived from untrusted HTTP body JSON. The `ActorContext` is a data contract, not authentication proof; its Pydantic validation and frozen/immutable behavior do not establish who created it.
2. **request_operation** is a server-owned constant for the single proposal-creation operation in this phase. The design adopts `"proposal.create"` as the explicitly proposed server-owned constant for this coordinator, labeled as a coordinator constant (not a pre-existing contract literal).
3. **resource_scope** is the canonical incident identifier resolved/validated by the server-side request/service context. It is not an arbitrary caller-provided scope string. The selected incident identifier must match the incident represented by the reconstructed source bundle and persisted snapshot.
4. **Scope construction**: The coordinator constructs `RequestIdempotencyScope` internally from those three values: `actor_id`, `request_operation`, and `resource_scope`. If a preconstructed `RequestIdempotencyScope` is passed between trusted internal functions, the coordinator asserts `scope.actor_id == actor.actor_id`, `scope.request_operation == PROPOSAL_CREATE_REQUEST_OPERATION`, and `scope.resource_scope == resolved_incident_id` before `request_idempotency_key_sha256()` or any database lookup. Mismatch is rejected deterministically before key hash, database lookup, audit append, or mutation.
5. **Raw key secrecy**: The raw idempotency key remains secret input; only its hash (`request_idempotency_key_sha256`) is persisted. Never log, trace, return, or put it into audit details.
6. **Expected scope for replay binding (R3.1-B)**: The coordinator hands the replay path its own `expected_scope` value — the same `RequestIdempotencyScope` it just derived from `actor.actor_id`, `PROPOSAL_CREATE_REQUEST_OPERATION`, and `resolved_incident_id`. It is passed as an explicit argument to `validate_and_resolve_existing(...)` and is compared against the persisted record's Pydantic-validated `scope` using semantic model equality. It is never read back from the database row, from a caller, or from the raw request: a row that echoes a scope does not prove that the scope belongs to this request. Because scope is already part of `request_idempotency_key_sha256`, a scope mismatch should be impossible for an honestly written row; that is exactly why a mismatch is treated as a persisted-integrity failure and **not** as a normal payload conflict. The persisted scope itself is stored in, and read from, the single Section 5.3 column `scope` — see the SQL ↔ contract mapping in Section 5.3 and the locked read helper in Section 6.3 (R3.2-A). The scope binding is additionally enforced at the resource level: before any replay event or replay result, the validated proposal's `incident_id` must equal `expected_scope.resource_scope` (R3.2-C).
7. **Actor attribution is mandatory on every path (R3.1-C)**: The blocked path may not treat the actor as optional. There is no "when available" attribution, no synthesized fallback actor, and no unattributed success event. If a trusted `ActorContext` is unavailable, the coordinator fails closed and does not claim that a `proposal_blocked` event was committed.

**Remediation — production reachability, clock injection, and deferred identity safeguards (normative; resolves F1/F3-class contradictions in earlier pseudocode).**

- **Production reachability under Choice 1-A.** `ActorContext` is data, not authentication proof; Pydantic validation, `frozen=True`, Protocol conformance, and factory-only construction conventions do **not** create an in-process security boundary, and no secret-constructor/sealed-object/Protocol-sandbox mechanism is specified or implied. Arbitrary code already executing inside the trusted process is **outside the external-caller threat model** of this design. Under Choice 1-A (production privileged creation disabled throughout Phase 0.28.2), the enforceable guarantee is therefore about the **production-reachable surface**: no production route, dependency, service registration, or startup composition in `main.py`/production wiring exposes any proposal-creation path. Acceptance (§8-derived production-composition test) attempts creation through **every production-reachable entry point** and asserts **zero persisted mutation** across the full inventory: `source_snapshots`, `operation_proposals`, `request_idempotency`, `execution_audit_events` (including blocked/replay events), and any `sqlite_sequence` change caused by attempted inserts. Physical DB-file/WAL byte identity is **not** asserted (reads, checkpoints, and WAL housekeeping may legitimately alter bytes without persisted-state mutation). A hand-constructed `ActorContext` passed directly to an imported coordinator function is **not** required to be rejected unless/until a future design specifies a concrete, enforceable boundary making that direct call untrusted; no such boundary is designed here.
- **Clock injection (Phase 0.28.2 common hardening).** The pseudocode parameter `now: datetime` (§6.3 line 1461) is caller-supplied time and must not survive into the implemented coordinator contract: production-internal timestamps and freshness decisions derive from an **injected `ExecutionClock`** (`execution_capabilities.py:62-67` Protocol; test harnesses may inject fixed clocks). An unavailable, untrusted, or failing clock fails closed before privileged use, with zero persisted mutation. This is coordinator hardening for internal/test composition; it does **not** by itself prove production identity.
- **No security-relevant `assert`.** The pseudocode `assert` checks (lines 1436, 1484–1486) vanish under `python -O` and are not controls. The implementation replaces them with explicit bounded runtime errors raised before key hashing, database lookup, audit append, or mutation (scope/actor mismatch is a persisted-integrity failure on the replay path per item 6 above, and a deterministic pre-lookup rejection on the creation path).
- **Deferred to the future identity-enablement milestone under Choice 1-A (not Phase 0.28.2 obligations):** the production trusted server-side producer that constructs `ActorContext` after its own authentication/authorization; production-composition rejection of `test_identity` contexts; required actor-expiry (`expires_at` present and later than trusted production `now_utc()`) enforcement; and production trusted-clock wiring. Under Choice 1-B these items return only after the separately specified/reviewed non-IdP trust-mechanism design (§9.3/authorization proposal Phase 4 prerequisite) — selecting B does not bypass it. Test-harness actor expiry values in Phase 0.28.2 are harness data (e.g., fixed-clock test doubles); no acceptance claim about production expiry enforcement may be derived from them.

### 6.3 Algorithm (every variable defined; one transaction owner per path)

**Coordinator-local freshness sentinel (R3-D)**: The blocked path raises a narrowly named internal sentinel from inside the creation transaction. It is a design pseudotype, **not** a persisted contract type and **not** a new product exception class. It carries only the bounded failure reason and the attempted identifier, which is retained solely as a non-relational audit detail. It deliberately carries **no** existence flag: whether the incident row still exists is a fact about the *creation* transaction, and by the time the separate blocked-event transaction starts a concurrent writer may have deleted the row. Existence is therefore re-derived inside the blocked-event transaction (R3.1-C) rather than trusted across a transaction boundary:

```python
class _CreationFreshnessFailure(Exception):
    # coordinator-local sentinel only; not a persisted or public contract type
    # R3.1-C — carries NO existence flag. See the blocked-event transaction below, which
    # re-queries the incident parent on the connection/transaction that inserts the event.
    def __init__(self, *, reason: str, incident_id: str):
        super().__init__(reason)
        self.reason = reason            # "incident_missing" | "material_state_changed"
        self.incident_id = incident_id  # resolved/attempted identifier (non-relational detail only)
```

The creation transaction owner must confirm rollback completed (see §6.3/§7.3) **before** the sentinel is caught and before a separate `proposal_blocked` audit transaction starts.

> **Legacy-pseudocode annotation (E1):** In the illustrative pseudocode immediately below, `now: datetime` is a legacy placeholder only and **MUST NOT** appear in the implemented coordinator contract — implementation uses an injected `ExecutionClock` (see the normative remediation note immediately above, §6.1). The shown security `assert` statements are likewise illustrative legacy pseudocode only and **MUST** be replaced in implementation by explicit bounded runtime errors raised before hashing, lookup, audit append, or mutation. This annotation changes no intended algorithm behaviour; the §6.1 remediation note controls where this pseudocode differs.

```python
def handle_idempotent_request(
    *, raw_key: str, resolved_incident_id: str, intent: OperationIntent,
    actor: ActorContext, now: datetime,
) -> ProposalRequestResult:
    # R3-B — Trusted actor and server-derived scope, enforced before any hashing or DB lookup.
    # `actor` is a trusted internal ActorContext supplied only by the server-side trust
    # boundary; it is never deserialized from client request JSON, and Pydantic/frozen
    # validation is composition proof, not authentication proof. `resolved_incident_id` is
    # the incident identifier resolved/validated by the server-side service context, not an
    # arbitrary caller-supplied scope string. The primary coordinator accepts no
    # caller-supplied RequestIdempotencyScope.
    PROPOSAL_CREATE_REQUEST_OPERATION = "proposal.create"  # coordinator-local constant; not a prior contract literal

    # R3.1-C — actor attribution is mandatory on EVERY path, including the blocked path.
    # A missing trusted actor fails closed here; no fallback actor is synthesized, no
    # unattributed success event is written, and no blocked-event commit is claimed.
    if actor is None:
        raise StoreError("trusted ActorContext is required for proposal creation; failing closed")

    scope = RequestIdempotencyScope(
        actor_id=actor.actor_id,
        request_operation=PROPOSAL_CREATE_REQUEST_OPERATION,
        resource_scope=resolved_incident_id,
    )
    # Reject any mismatch before key hash, before any read/query, before any audit/mutation.
    assert scope.actor_id == actor.actor_id
    assert scope.request_operation == PROPOSAL_CREATE_REQUEST_OPERATION
    assert scope.resource_scope == resolved_incident_id

    # R3.1-B — the expected scope used to bind a persisted replay record is exactly this
    # coordinator-derived value. Never a caller-supplied scope, never a value read back out
    # of the idempotency row. It is passed explicitly into the replay-validation helper.
    expected_scope = scope

    key_sha256 = request_idempotency_key_sha256(raw_key=raw_key, scope=scope)
    request_payload_sha256 = canonical_contract_sha256(intent, record_type="request-payload")

    # ---- Outer SQLite error-handling structure (M1, normative) ----
    # ONE outer `try` — inside the single coordinator-connection `with` below — encloses
    # the COMPLETE database lifecycle: the B0 probe, the B1 scope check, the creation
    # transaction (BEGIN IMMEDIATE, body, COMMIT), rollback confirmation after a
    # freshness rejection, and the separate blocked-event transaction (BEGIN IMMEDIATE,
    # body, COMMIT). Its `except sqlite3.OperationalError` is therefore NOT a sibling of
    # the creation `try`: a sibling handler can never catch failures raised inside the
    # `except _CreationFreshnessFailure` handler (the blocked-event transaction) or B0
    # failures raised before that `try` existed. The handler must run INSIDE the
    # `with self._connect()` block, while the connection is still open, so it can inspect
    # `connection.in_transaction`; on discard paths the connection is closed by the
    # `with` exit and never reused. Classification is the shared §7.4 rule: primary
    # `errorcode & 0xFF` == 5 (SQLITE_BUSY) / 6 (SQLITE_LOCKED) / otherwise generic
    # `StoreError`; missing Python 3.11+ error metadata falls through to the generic
    # branch and is never guessed from exception type or message text.
    with self._connect() as connection:
        try:
            # ---- B0 — Bounded read-only existence probe (do NOT open a long-lived transaction) ----
            # R3.2-A — B0 needs one fact only: does a row for this key exist? It therefore selects the
            # constant 1 from the declared DDL table and names no other column. It never selects,
            # caches, or trusts the scope (or any other column) outside the write lock: every persisted
            # value is read exactly once, under BEGIN IMMEDIATE, through query_idempotency_record(...).
            # A fast hit never reconstructs current source data; a fast miss does. On this
            # autocommit connection (`isolation_level=None`) the bare SELECT opens no
            # transaction (`connection.in_transaction` stays False), so a B0
            # OperationalError reaches the outer handler with nothing to roll back.
            fast_row = connection.execute(
                "SELECT 1 FROM request_idempotency WHERE idempotency_key_sha256 = :k",
                {"k": key_sha256},
            ).fetchone()
            fast_hit = fast_row is not None

            # ---- B1 — Reconstruct the source bundle only when the fast lookup misses ----
            # R3-A: a known replay must NOT reconstruct today's evidence. Reconstruct only on the
            # creation path, outside the write lock, preserving original Phase 0.25–0.27 serializers
            # and digests. Bind the resolved incident identifier.
            source_bundle = None
            if not fast_hit:
                source_bundle = reconstruct_source_chain(intent)  # outside the write lock
                if source_bundle.incident_id != resolved_incident_id:
                    raise StoreError("resolved incident id does not match reconstructed source bundle")

            # ---- Single write transaction owner ----

            # The blocked-event transaction is only attempted after a confirmed rollback (R3-C/R3-F).
            try:
                with self._write(connection):  # sole BEGIN IMMEDIATE owner (store.py:311); never nested
                    # B1-3 — Re-read the idempotency row under the write lock (race resolution).
                    existing = query_idempotency_record(connection, key_sha256)

                    if existing is not None:
                        # A fast miss followed by a locked present row is a concurrent winner:
                        # take the validated replay/conflict path, never continue to creation.
                        return validate_and_resolve_existing(
                            connection, existing, key_sha256, expected_scope,
                            request_payload_sha256, actor, now
                        )  # ProposalReplayResult | IdempotencyConflictResult

                    if fast_hit and existing is None:
                        # A fast hit followed by a missing locked row violates the retention
                        # invariant. Phase 0.28.2 defines no GC and no deletion path; fail closed
                        # and never turn the vanished historical key into a new create.
                        raise StoreError(
                            "persisted idempotency record vanished under lock; retention invariant violated"
                        )

                    # B1-4 — Creation freshness: re-read the incident's current material state
                    # inside the write transaction and compare to the captured snapshot.
                    incident_row = connection.execute(
                        "SELECT incident_id, version, status FROM incidents WHERE incident_id = :iid",
                        {"iid": resolved_incident_id},
                    ).fetchone()
                    if incident_row is None:
                        raise _CreationFreshnessFailure(
                            reason="incident_missing",
                            incident_id=resolved_incident_id,
                        )
                    if (incident_row[0] != source_bundle.incident_id
                            or incident_row[1] != source_bundle.incident_version
                            or incident_row[2] != source_bundle.incident_status):
                        raise _CreationFreshnessFailure(
                            reason="material_state_changed",
                            incident_id=resolved_incident_id,
                        )

                    # B1-6 — Fresh state: atomic creation of snapshot, proposal, idempotency row,
                    # and proposal_created event in this one transaction.
                    snapshot_id, proposal_id, proposal, response_reference = persist_new_proposal(
                        connection, source_bundle, intent, actor, now
                    )
                    insert_idempotency_record(
                        connection, key_sha256, scope, request_payload_sha256,
                        proposal_id, response_reference, now,
                    )
                    append_audit(connection, "proposal_created", actor, now, key_sha256, proposal)
                    return ProposalCreatedResult(proposal_id, response_reference)

            except _CreationFreshnessFailure as freshness:
                # R3-F: the creation transaction owner must have rolled back and confirmed it
                # (connection.in_transaction is False) before the blocked event may be written on
                # this connection. If rollback failed or its status is uncertain, do not reuse the
                # connection, do not start a second transaction, and do not claim the event exists.
                # `_rollback_confirmed` returns `(confirmed, rollback_failure)`, retaining any
                # rollback `OperationalError` in a separate variable before leaving its `except`
                # block, so neither failure is lost. On the discard path the `StoreError` is
                # chained `from` the rollback failure (when one occurred) while this handler is
                # still active, so the freshness sentinel remains accessible as its implicit
                # `__context__`; both exceptions stay available for internal diagnosis.
                rollback_confirmed, rollback_failure = _rollback_confirmed(connection)
                if not rollback_confirmed:
                    connection.close()
                    if rollback_failure is not None:
                        raise StoreError(
                            "creation transaction rollback could not be confirmed; "
                            "blocked event not written; transaction outcome uncertain"
                        ) from rollback_failure
                    raise StoreError(
                        "creation transaction rollback could not be confirmed; "
                        "blocked event not written; transaction outcome uncertain"
                    ) from freshness

                # R3-C — Separate, independent proposal_blocked transaction AFTER confirmed rollback.
                # Actor attribution stays mandatory here: `actor` was rejected as unavailable at
                # coordinator entry, so this path can never write an unattributed blocked event.
                with self._write(connection):
                    # R3.1-C — Re-query the incident parent INSIDE this transaction, on the same
                    # connection and transaction that will insert the event. freshness.incident_id is
                    # used only as the identifier to look up; the sentinel carries no existence claim.
                    # The second writer transaction is what makes the check-and-insert atomic, so a
                    # concurrent delete cannot invalidate the parent in between.
                    blocked_parent_row = connection.execute(
                        "SELECT incident_id FROM incidents WHERE incident_id = :iid",
                        {"iid": freshness.incident_id},
                    ).fetchone()
                    # Row present -> its canonical stored incident ID becomes AuditEvent.incident_id.
                    # Row absent  -> AuditEvent.incident_id = None, and the attempted identifier is
                    #                kept only as the bounded, non-relational requested_incident_id
                    #                detail (never as a dangling FK).
                    audit_incident_id = None if blocked_parent_row is None else blocked_parent_row[0]

                    # Blocked path persists no snapshot/proposal/idempotency rows. FK projections:
                    # - proposal_id = None           (no proposal row exists)
                    # - source_snapshot_id = None    (failed-attempt snapshot was never persisted)
                    # - request_idempotency_key_sha256 = None (no request_idempotency parent row)
                    # - incident_id = audit_incident_id, i.e. the value derived from the in-transaction
                    #   re-query above — never freshness.incident_existed, which no longer exists.
                    # append_audit() seals ONE AuditEvent and derives every SQL projection from that
                    # same model, so a body/projection pair is never constructed independently. A
                    # non-secret request-key fingerprint (if wanted) is stored only via a valid
                    # bounded detail key, never the raw key.
                    append_audit(
                        connection,
                        "proposal_blocked",
                        actor,
                        now,
                        incident_id=audit_incident_id,
                        proposal_id=None,
                        source_snapshot_id=None,
                        request_idempotency_key_sha256=None,
                        details=(
                            ("freshness_reason", freshness.reason),
                            ("requested_incident_id", freshness.incident_id),
                        ),
                    )
                # Because blocked creation writes no idempotency row, repeated client attempts can
                # each produce one blocked event. No global exactly-once blocked-event emission is
                # claimed; achieving that needs persistent idempotency state and owner approval.
                # Reached ONLY after the `with self._write(connection)` block above exits
                # without raising — i.e. after its COMMIT succeeded. A blocked INSERT or
                # COMMIT OperationalError propagates to the OUTER handler instead; this
                # result is never returned for a failed or uncertain commit.
                return ProposalBlockedResult()

        except sqlite3.OperationalError as exc:
            # OUTER handler (M1) — reached from B0, from the creation transaction
            # (BEGIN IMMEDIATE, body writes, or COMMIT on `with self._write` exit), from
            # a rollback failure propagated out of `_write` (§6.3 rollback helper), and
            # from inside the `except _CreationFreshnessFailure` handler (blocked-event
            # BEGIN / re-query / INSERT, or its COMMIT). Shared classifier (§7.4):
            # Python 3.10 lacks sqlite_errorcode/sqlite_errorname; fall through to the
            # generic branch. Never infer BUSY from type or message text.
            primary_code = None
            if hasattr(exc, "sqlite_errorcode") and exc.sqlite_errorcode is not None:
                primary_code = exc.sqlite_errorcode & 0xFF
            if primary_code == 5:  # SQLITE_BUSY (incl. extended BUSY values)
                message = "idempotent request blocked by database busy/lock contention; timeout exhausted"
            elif primary_code == 6:  # SQLITE_LOCKED (incl. extended LOCKED values)
                # same-connection or shared-cache contention; NOT a busy timeout, not another
                # independent connection.
                message = "idempotent request blocked by SQLITE_LOCKED (same-connection/shared-cache contention)"
            else:
                message = "idempotent request failed with an operational storage error"
            # Roll back ONLY when a transaction is active. A B0 autocommit read and a
            # failed BEGIN IMMEDIATE normally leave `in_transaction` False (no ROLLBACK
            # attempted); a failed COMMIT may leave it True (roll back only now, after
            # inspecting state). A rollback failure never overwrites the primary
            # failure: both stay in the exception chain (`from` cause + implicit
            # context) for internal diagnosis.
            rollback_failure = None
            if connection.in_transaction:
                try:
                    connection.execute("ROLLBACK")
                except sqlite3.OperationalError as rollback_exc:
                    rollback_failure = rollback_exc
            # Always raise: a failed/uncertain COMMIT is never reported as success, no
            # Created/Blocked result is returned after this point, and the connection
            # is discarded (closed, never reused) by the surrounding `with` exit. If
            # rollback itself failed, the transaction outcome is uncertain.
            if rollback_failure is not None:
                raise StoreError(message) from rollback_failure
            raise StoreError(message) from exc
```

**Outer SQLite error-handling structure (M1, normative)** — The pseudocode above has exactly one `except sqlite3.OperationalError` for the coordinator, and it is the OUTER handler: its `try` starts before B0 and encloses B0, the creation transaction, freshness-rollback confirmation, and the blocked-event transaction, all inside the single `with self._connect() as connection:` block (the handler runs while the connection is still open, because inspecting `connection.in_transaction` on a closed connection is itself an error). Coverage is exhaustive over the coordinator's database lifecycle: (a) **B0** — the preliminary idempotency `SELECT` executes inside the outer `try`, so its failure is classified like any other, with no rollback attempted (autocommit read, `in_transaction` False) and zero mutation; (b) **creation transaction** — its `BEGIN IMMEDIATE`, body statements, locked re-read, freshness checks, inserts, and COMMIT on `with self._write(...)` exit are all inside the outer `try` (a `return` inside that `with` body executes only after COMMIT succeeds, so a COMMIT failure can never produce a created/replay/conflict result); (c) **freshness rollback** — a rollback failure propagated out of `_write`'s own unguarded `ROLLBACK` reaches the outer handler, while a rollback failure inside `_rollback_confirmed(...)` is retained by that helper and returned as `(False, rollback_failure)`, takes the discard path below (connection discarded, blocked-event transaction never attempted), and is preserved alongside the freshness sentinel in the exception chain: the caller raises `StoreError` chained `from` the rollback failure while still inside `except _CreationFreshnessFailure`, so the sentinel remains the `StoreError`'s implicit `__context__`; and (d) **blocked-event transaction** — begun only after confirmed rollback, entirely inside the freshness `except` handler but still inside the outer `try`, so its `BEGIN IMMEDIATE`, in-transaction re-query, `proposal_blocked` INSERT, and COMMIT failures — which no sibling `except` attached to the creation `try` could ever catch — all reach the same outer classifier. The classifier preserves the §7.4 rule unchanged: primary code `errorcode & 0xFF` == 5 is `SQLITE_BUSY`, == 6 is `SQLITE_LOCKED`, anything else (including missing Python 3.11+ `sqlite_errorcode` metadata) is a generic bounded `StoreError`, never inferred from exception type or message text, and no new exception class is introduced. On any `OperationalError` the handler rolls back **only if** `connection.in_transaction` is true at that moment, preserves the primary failure and any rollback failure together in the exception chain for diagnosis, and always raises the classified `StoreError` — in particular after a failed COMMIT it inspects `in_transaction`, rolls back only if still active, and never treats an uncertain commit as success. An uncertain rollback (rollback attempted and failed, or outcome otherwise unconfirmed) means the connection is discarded (closed by the `with` exit, never reused) and the blocked-event transaction is **never** attempted. `ProposalBlockedResult` is returned only after the blocked-event `with self._write(...)` block exits without raising, i.e. only after that audit transaction's COMMIT succeeds; no blocked result and no blocked-event persistence is ever claimed on a failure path. Acceptance specifications: §8 items 140–143.

**Locked record read helper (R3.2-A, normative)** — `query_idempotency_record(connection, key_sha256)` is the only place a persisted idempotency row is read. It runs inside the already-open `BEGIN IMMEDIATE` transaction, is strictly read-only, opens no transaction, and never writes.

```python
class PersistedIdempotencyRow(NamedTuple):
    # Field names are exactly the Section 5.3 DDL column names. No attribute is renamed.
    idempotency_key_sha256: str
    scope: str                          # canonical JSON text of RequestIdempotencyScope
    request_payload_sha256: str
    linked_resource_type: str
    linked_resource_id: str
    response_reference: str
    created_at: str
    status: str
    tombstoned_at: str | None

def query_idempotency_record(connection, key_sha256: str) -> PersistedIdempotencyRow | None:
    row = connection.execute(
        "SELECT idempotency_key_sha256, scope, request_payload_sha256, "
        "linked_resource_type, linked_resource_id, response_reference, created_at, "
        "status, tombstoned_at FROM request_idempotency WHERE idempotency_key_sha256 = :k",
        {"k": key_sha256},
    ).fetchone()
    if row is None:
        return None
    return PersistedIdempotencyRow(*row)
```

Contract: the projection list is the complete set of Section 5.3 columns in DDL order, selected under their exact names (`scope` — never `scope_json`, never `scope AS scope_json`); the returned tuple is positionally bound to same-named fields, so a renamed, added, or removed column fails at construction instead of silently shifting attributes. `None` is returned only when no row exists for that primary key, which is distinct from a row that is later rejected by validation. Storage errors propagate as the existing bounded `StoreError`. The helper performs no validation, coercion, defaulting, or repair; the `scope` text is validated by the replay helper with `RequestIdempotencyScope.model_validate_json(...)`.

**Replay validation helper (R3-A / R3.1-B / R3.2-C / R3.3-A / R3.3-B / R3.4-A)** — `validate_and_resolve_existing(...)` runs inside the already-open write transaction and never reconstructs current source data. Its single call site sits inside the sole `BEGIN IMMEDIATE` block and therefore serves **both** routes: the fast-hit route (fast lookup hit, row re-read under the lock) and the locked re-read/race route (fast lookup missed, a concurrent winner inserted the row). Every caller must pass both `looked_up_key_sha256` and `expected_scope`; a future second call site may not omit either.

The helper reads exactly two persisted rows: the idempotency row through `query_idempotency_record(...)` and the referenced source row through `query_source_snapshot(...)` (defined with `PersistedSourceSnapshotRow` and `validate_stored_source_bodies` in Section 4.3). Its gates run in this fixed order, and every gate is fail-closed:

1. `1a`–`1c`: key fingerprint, expected scope, linked resource type.
2. `2a`: tombstone classification (before ACTIVE-record validation, for the reason stated inline).
3. `3`–`6`: proposal row presence, model validation (self-excluded `proposal_sha256`), unconditional canonical-body equality, projection equality.
4. `7`–`10`: source row read, R3.3-B(A) body hashes, (B) format versions, (C) legacy phase digests.
5. `11`: the R3.4-A(D) semantic body-to-snapshot identity and captured-metadata bindings.
6. `12`: R3.3-B(E) complete source-reference projection comparison.
7. `13`: R3.3-B(F) aggregate envelope.
8. `14`–`14a`: cross-record identity and the R3.2-C expected-incident binding.
9. `14b`: the R3.3-A record-to-proposal payload binding.
10. `15`–`17`: ordinary replay-versus-conflict classification, no freshness comparison, exactly one audit event, and the unchanged persisted `response_reference` on replay.

```python
def validate_and_resolve_existing(
    connection, existing, looked_up_key_sha256, expected_scope,
    request_payload_sha256, actor, now,
):
    # R3.1-B — `looked_up_key_sha256` is the exact PK value used for the lookup, and
    # `expected_scope` is the coordinator-derived scope for THIS request (trusted actor_id +
    # coordinator-owned request_operation + server-resolved incident). Neither is ever taken
    # from the persisted row. Identical checks run on the unlocked fast path's locked re-read.
    #
    # 1. Rebuild RequestIdempotencyRecord from persisted columns (Pydantic-validated scope).
    record = RequestIdempotencyRecord(
        idempotency_key_sha256=existing.idempotency_key_sha256,
        scope=RequestIdempotencyScope.model_validate_json(existing.scope),
        request_payload_sha256=existing.request_payload_sha256,
        linked_resource_type=existing.linked_resource_type,
        linked_resource_id=existing.linked_resource_id,
        response_reference=existing.response_reference,
        created_at=existing.created_at,
        status=existing.status,
        tombstoned_at=existing.tombstoned_at,
    )
    # ---- R3.1-B persisted-integrity binding. These three checks run BEFORE the row may be
    # classified as replay or as a payload conflict, and each one fails CLOSED:
    # a mismatch is never returned as a replay and is never downgraded to a normal
    # idempotency payload conflict, because in both cases the stored row would not be provably
    # bound to this request.

    # 1a. Key fingerprint. The raw key is intentionally not persisted, so the fingerprint
    #     cannot be re-derived from input; it must equal the exact PK value used for lookup.
    if record.idempotency_key_sha256 != looked_up_key_sha256:
        raise StoreError("idempotency record key fingerprint mismatch")

    # 1b. Scope binding. Semantic model equality after Pydantic validation of the stored scope
    #     against the coordinator-derived expected scope. A correctly shaped record is not proof
    #     that its scope belongs to this request.
    if record.scope != expected_scope:
        raise StoreError("idempotency record scope does not match the expected request scope")

    # 1c. Linked resource type. This phase writes proposal-typed records only.
    if record.linked_resource_type != "proposal":
        raise StoreError("idempotency record linked_resource_type is not proposal")

    # 2a. TOMBSTONE collision is a conflict, never a replay (reached only after 1a-1c pass).
    #     R3.3-A — this classification is deliberately BEFORE the ACTIVE-record proposal and
    #     snapshot validation: a tombstone is a retention marker that forbids silent key reuse,
    #     not a replayable record, and Phase 0.28.2 creates none. Requiring a tombstone row to
    #     satisfy the ACTIVE payload/proposal binding would invent compaction semantics this
    #     phase does not define, while ON DELETE RESTRICT already keeps its linked proposal.
    if record.status == "TOMBSTONE":
        append_audit(connection, "request_idempotency_conflict", actor, now, looked_up_key_sha256)
        return IdempotencyConflictResult()

    # 2b. R3.3-A — the incoming-versus-record payload comparison is NOT decided here. The
    #     stored payload hash must first be proven to describe the intent inside the linked,
    #     validated proposal (step 14b). Only then may the incoming payload decide replay versus
    #     ordinary conflict (step 15). A mismatch at 14b is a persisted-integrity failure.

    # 3. Load the persisted proposal row. Missing row is an integrity failure.
    prow = connection.execute(
        "SELECT proposal_id, incident_id, proposal_sha256, proposal_body, "
        "source_snapshot_id, created_at FROM operation_proposals WHERE proposal_id = :pid",
        {"pid": record.linked_resource_id},
    ).fetchone()
    if prow is None:
        raise StoreError("persisted proposal row missing for ACTIVE idempotency record")

    # 4. Re-validate the proposal; model validator recomputes proposal_sha256 (self-excluded).
    proposal = OperationProposal.model_validate_json(prow[3])

    # 5. Canonical serialized body equality is UNCONDITIONAL.
    if canonical_json_body(proposal.model_dump(mode="python")) != prow[3]:
        raise StoreError("proposal body is not in canonical stored representation")

    # 6. Compare every SQL projection against the validated model, without coercion.
    if proposal.proposal_id != prow[0]:
        raise StoreError("proposal_id projection mismatch")
    if proposal.incident_id != prow[1]:
        raise StoreError("incident_id projection mismatch")
    if proposal.proposal_sha256 != prow[2]:
        raise StoreError("proposal_sha256 projection mismatch")
    if proposal.source_snapshot.snapshot_id != prow[4]:
        raise StoreError("source_snapshot_id projection mismatch")
    if format_canonical_timestamp(proposal.created_at) != prow[5]:
        raise StoreError("created_at projection mismatch")

    # 7. Load the exact source_snapshots row referenced by the validated proposal.
    #     R3.3-B — the complete row is selected by name in DDL order (Section 5.1 read rule),
    #     including the three format-version columns and the three body-hash columns that the
    #     earlier revision silently omitted. Attributes are the DDL column names.
    srow = query_source_snapshot(connection, proposal.source_snapshot.snapshot_id)
    if srow is None:
        raise StoreError("persisted source snapshot row missing for validated proposal")
    ref = proposal.source_snapshot

    # 8. R3.3-B(A) — additive body hashes over the EXACT TEXT returned by SQLite, UTF-8
    #    encoded, compared with the persisted body-hash projections. No parse, no reserialize.
    ev_body_sha256 = hashlib.sha256(srow.evidence_body.encode("utf-8")).hexdigest()
    inv_body_sha256 = hashlib.sha256(srow.investigation_body.encode("utf-8")).hexdigest()
    rem_body_sha256 = hashlib.sha256(srow.remediation_plan_body.encode("utf-8")).hexdigest()
    if (ev_body_sha256 != srow.evidence_body_sha256
            or inv_body_sha256 != srow.investigation_body_sha256
            or rem_body_sha256 != srow.remediation_plan_body_sha256):
        raise StoreError("stored source body does not match its persisted body hash projection")

    # 9. R3.3-B(B) — all three persisted format versions are read and compared with the
    #    validated proposal's reference. Literal 1 is never injected here.
    if (srow.evidence_format_version != ref.digests.evidence_format_version
            or srow.investigation_format_version != ref.digests.investigation_format_version
            or srow.remediation_plan_format_version != ref.digests.remediation_plan_format_version):
        raise StoreError("persisted source format version does not match the proposal reference")

    # 10. R3.3-B(C) — each stored body is re-validated against its original phase contract and
    #     re-digested with that phase's pinned hash semantics, then compared with BOTH the
    #     persisted legacy digest column and the proposal reference. Body cross-links are checked
    #     inside the helper. Any phase-validator rejection is re-raised as the bounded StoreError.
    bodies = validate_stored_source_bodies(srow)  # Section 4.3 helper contract
    if (bodies.evidence_sha256 != srow.evidence_sha256
            or bodies.investigation_sha256 != srow.investigation_sha256
            or bodies.remediation_plan_sha256 != srow.remediation_plan_sha256):
        raise StoreError("stored source body does not match its persisted legacy digest")
    if (bodies.evidence_sha256 != ref.digests.evidence_sha256
            or bodies.investigation_sha256 != ref.digests.investigation_sha256
            or bodies.remediation_plan_sha256 != ref.digests.remediation_plan_sha256):
        raise StoreError("recomputed legacy digest does not match the proposal reference")

    # 11. R3.4-A(D) — semantic body-to-snapshot binding. A, B, and C can all pass while the
    #     three validated bodies describe a DIFFERENT incident or different captured metadata,
    #     because an attacker who rewrites the bodies can re-seal every body hash, legacy digest,
    #     cross-link, and the aggregate envelope consistently. Compare the bodies with the
    #     persisted row (the captured values), never with the incident's current mutable state.
    validate_source_body_bindings(srow, bodies)  # Section 4.3 helper; reads no database row

    # 12. R3.3-B(E) — every SourceSnapshotReference field against its stored row projection.
    #     IncidentStatus is a plain str Literal at runtime, so this is exact string equality with
    #     no str() coercion, no casefolding, and no trimming.
    if (ref.snapshot_id != srow.snapshot_id or ref.incident_id != srow.incident_id
            or ref.incident_version != srow.incident_version
            or ref.incident_status != srow.incident_status
            or ref.digests.evidence_format_version != srow.evidence_format_version
            or ref.digests.investigation_format_version != srow.investigation_format_version
            or ref.digests.remediation_plan_format_version != srow.remediation_plan_format_version
            or ref.digests.evidence_sha256 != srow.evidence_sha256
            or ref.digests.investigation_sha256 != srow.investigation_sha256
            or ref.digests.remediation_plan_sha256 != srow.remediation_plan_sha256
            or ref.source_snapshot_sha256 != srow.source_snapshot_sha256
            or format_canonical_timestamp(ref.captured_at) != srow.captured_at
            or ref.hashes_computed_by != srow.hashes_computed_by):
        raise StoreError("source snapshot reference projection mismatch")

    # 13. R3.3-B(F) — the Section 4.2 aggregate envelope is rebuilt ONLY NOW, from the persisted
    #     projections proven above, and compared with the stored value and the reference.
    envelope = build_source_snapshot_envelope(
        snapshot_id=srow.snapshot_id, incident_id=srow.incident_id,
        incident_version=srow.incident_version, incident_status=srow.incident_status,
        evidence_format_version=srow.evidence_format_version,
        investigation_format_version=srow.investigation_format_version,
        remediation_plan_format_version=srow.remediation_plan_format_version,
        evidence_sha256=srow.evidence_sha256,
        investigation_sha256=srow.investigation_sha256,
        remediation_plan_sha256=srow.remediation_plan_sha256,
        evidence_body_sha256=ev_body_sha256,
        investigation_body_sha256=inv_body_sha256,
        remediation_plan_body_sha256=rem_body_sha256,
        captured_at=srow.captured_at, hashes_computed_by=srow.hashes_computed_by,
    )
    recomputed_snapshot_sha256 = canonical_sha256(
        envelope, record_type="source-snapshot-reference", contract_version=1
    )
    if (recomputed_snapshot_sha256 != srow.source_snapshot_sha256
            or recomputed_snapshot_sha256 != ref.source_snapshot_sha256):
        raise StoreError("source_snapshot_sha256 aggregate envelope mismatch")

    # 14. Enforce cross-record identity.
    if record.linked_resource_id != proposal.proposal_id:
        raise StoreError("idempotency linked id != proposal id")
    if proposal.incident_id != srow.incident_id:
        raise StoreError("proposal incident id != snapshot incident id")
    if proposal.source_snapshot.snapshot_id != srow.snapshot_id:
        raise StoreError("embedded proposal snapshot id != source row snapshot id")

    # 14a. R3.2-C — bind the validated proposal to the expected incident scope of THIS request.
    #      A scope-correct idempotency record can still link to a fully valid proposal/snapshot
    #      chain that belongs to a DIFFERENT incident: the preceding A–F chain gates and the
    #      cross-record identity checks would pass because the proposal and the snapshot agree. The persisted-integrity binding is
    #      therefore `proposal.incident_id == expected_scope.resource_scope`, checked BEFORE any
    #      replay audit append and before any replay return. This mismatch is a persisted-
    #      integrity failure: it is never a replay and never a payload conflict, and no
    #      request_idempotency_replay event may be appended on this path.
    if proposal.incident_id != expected_scope.resource_scope:
        raise StoreError(
            "linked proposal incident does not match the expected request scope; "
            "persisted-integrity failure"
        )

    # 14b. R3.3-A — bind the persisted payload hash to the exact intent inside the linked,
    #      validated proposal. proposal_sha256 proves the proposal is internally consistent;
    #      steps 1a–14a prove the row and chain agree with each other; only this check proves
    #      that the row's payload hash describes THIS proposal's intent.
    #      Exact pinned signature: no contract_version argument (derived from the model), no
    #      partial dict, no reconstructed field subset, and no raw key in this payload hash.
    bound_payload_sha256 = canonical_contract_sha256(
        proposal.intent, record_type="request-payload"
    )
    if bound_payload_sha256 != record.request_payload_sha256:
        # Persisted-integrity failure: never a replay, never a conflict, no audit event.
        raise StoreError(
            "idempotency request_payload_sha256 does not match the linked proposal intent; "
            "persisted-integrity failure"
        )

    # 15. R3.3-A — only now may the incoming request be classified. `bound_payload_sha256`
    #     equals `record.request_payload_sha256` (14b), and the incoming value was computed by
    #     the coordinator with the same helper from the validated request intent (Section 6.1).
    #     A different incoming payload is the documented ordinary conflict, never a replay, and
    #     never returns the existing proposal id in a success shape.
    if bound_payload_sha256 != request_payload_sha256:
        append_audit(connection, "request_idempotency_conflict", actor, now, looked_up_key_sha256)
        return IdempotencyConflictResult()

    # 16. Do NOT compare the historical snapshot's incident version/status to the incident's
    # current version/status. That is a creation-time freshness check only and must not
    # invalidate a historically sound stored proposal.

    # 17. Validation passed: append exactly one replay event (FK parent now exists) and return.
    #     R3.1-B response_reference boundary: the contract type is BoundedText only — no URI,
    #     URL, or proposal-ID encoding is defined by the pinned contract. It was validated by the
    #     RequestIdempotencyRecord field constraints and the linked resource is proven to be this
    #     exact validated proposal (steps 14–16). Return the EXACT persisted value unchanged:
    #     do not parse it as a proposal ID, do not require it to contain one, and do not rewrite
    #     or normalize it into an invented scheme.
    append_audit(connection, "request_idempotency_replay", actor, now, looked_up_key_sha256)
    return ProposalReplayResult(record.linked_resource_id, record.response_reference)
```

**Rollback confirmation helper (R3-F)** — returns `(confirmed, rollback_failure)`: `confirmed` is `True` only when the connection has no active transaction and any required rollback already succeeded; `rollback_failure` is the retained rollback `sqlite3.OperationalError`, or `None` when no rollback attempt failed:

```python
def _rollback_confirmed(connection) -> tuple[bool, sqlite3.OperationalError | None]:
    # Attempt rollback only when a transaction is actually active.
    if connection.in_transaction:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.OperationalError as rollback_exc:
            # Rollback itself failed: transaction outcome is uncertain. Do NOT reuse the
            # connection and do NOT claim success. Retain the rollback exception in a
            # separate variable before leaving this `except` block (Python deletes the
            # `except ... as` target at block exit; copying it here preserves it beyond
            # that block, whereas merely returning `False` would discard it) and return
            # it to the caller.
            rollback_failure = rollback_exc
            return False, rollback_failure
    return not connection.in_transaction, None
```

At the §6.3 call site the caller unpacks `rollback_confirmed, rollback_failure = _rollback_confirmed(connection)`. If `rollback_confirmed` is `False` and `rollback_failure is not None`, it discards the connection and raises `StoreError(...) from rollback_failure` while still inside `except _CreationFreshnessFailure as freshness:`, so the rollback failure is the `StoreError`'s `__cause__` and the freshness sentinel remains accessible as its implicit `__context__` — both exceptions are preserved for internal diagnosis. If `rollback_confirmed` is `False` with `rollback_failure is None` (a rollback was attempted but the connection still reports an active transaction), it discards the connection and raises `StoreError(...) from freshness` as before. In neither unconfirmed case is the blocked-event transaction started.

The future implementation requirement is explicit: the pinned `_write()` (`store.py:311`) issues `ROLLBACK` inside its body-exception handler and does **not** guard against a rollback that itself raises, so a rollback failure can mask the primary exception; it also does not catch a failed `COMMIT`, leaving the caller to inspect `connection.in_transaction`. Because the existing helper cannot guarantee both failures are retained on Python 3.10 (no `ExceptionGroup`, no `BaseException.add_note`), the transaction owner — or a narrowly revised `_write()` — must be responsible for: (a) attempting rollback only when `in_transaction` is true; (b) preserving both the primary and rollback exceptions for internal diagnosis; (c) never claiming a rollback that was not confirmed; and (d) after a failed `COMMIT`, checking `in_transaction` and rolling back only if still active. This is a **pre-implementation requirement**, not permission to modify `store.py` in this documentation task. In the §6.3 pseudocode these duties are discharged by the M1 outer `except sqlite3.OperationalError` handler (which is also where a `_write` rollback failure that masks the freshness sentinel lands, and where a failed `COMMIT` is inspected via `in_transaction` before any rollback), together with the `_rollback_confirmed(...)` discard path for a rollback failure handled inside the freshness handler, which returns `(False, rollback_failure)` so the caller can chain `StoreError` `from` the rollback failure with the freshness sentinel preserved as its implicit `__context__`; neither path attempts the blocked-event transaction on an uncertain rollback.

**Response-reference contract boundary (R3.1-B, normative)**: The pinned `RequestIdempotencyRecord.response_reference` type is `BoundedText`. The current contract defines **no** URI, URL, proposal-ID encoding, or any other semantic format for this value (Section 2). The following rules are therefore mandatory on both the creation path that writes it and the replay path that returns it:

1. Validate it only through the existing `RequestIdempotencyRecord` field constraints — never through an invented parser or format check.
2. Validate that the record's linked resource type and ID match the fully validated proposal (`linked_resource_type == "proposal"`; `linked_resource_id == proposal.proposal_id`).
3. After every persisted-integrity check passes, return the **exact persisted `response_reference` unchanged** — no normalization, no re-encoding, no rewrite.

Do not invent a URI scheme, do not parse the value as a proposal ID, and do not require it to contain the proposal ID. If a stronger semantic binding than the existing `BoundedText` contract is ever required, that is a **future owner/design decision** (and a contract change), not something to invent in Phase 0.28.2 or Round 3.1.



### 6.4 Audit-transaction semantics (one rule everywhere)



- Fast pre-check hit → re-enter a bounded write transaction, re-read/revalidate under `BEGIN IMMEDIATE`, bind the row to this request (key digest, `expected_scope`, linked resource type — R3.1-B) before any classification, then validate the persisted idempotency → proposal → snapshot chain in full: proposal body/hash/projections, R3.3-B(A) exact stored-body hashes, (B) persisted format versions against the reference, (C) original Phase 0.25–0.27 digest recomputation against both the columns and the reference, (D) the R3.4-A semantic body-to-snapshot identity and captured-metadata bindings, (E) every reference field, and only then (F) the aggregate envelope; require the validated proposal's `incident_id` to equal `expected_scope.resource_scope` (R3.2-C), then require `record.request_payload_sha256 == canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")` (R3.3-A), and only after that classify the incoming payload as replay or conflict and append exactly one event before commit. No source reconstruction occurs on a known replay. The unlocked fast lookup is never the authority; the locked re-read repeats every check.

- Persisted-integrity failure → no replay event, no conflict event, no success-shaped result. A failed R3.3-A payload/proposal binding, a failed R3.3-B body-hash, version, legacy-digest, reference, or envelope check, a failed R3.4-A body-to-row identity, captured-metadata, or supported-version check, or any earlier binding failure raises the bounded `StoreError` and rolls the transaction back. An inner-payload mismatch is therefore an ordinary conflict **only** when the stored row and its linked chain are themselves intact.

- Race path (another request won) → append matching replay/conflict event inside the already-open transaction; never a nested `_write()`.

- Fresh request → snapshot, proposal, idempotency record, and `proposal_created` event atomically.

- Freshness mismatch → creation transaction rolls back; a **separate** `proposal_blocked` write transaction runs only after rollback is confirmed (`connection.in_transaction` is false). If rollback fails or its state is uncertain, the connection is discarded and no blocked event or blocked result is claimed (R3-C/R3-F). A rollback `sqlite3.OperationalError` propagated out of `_write` reaches the §6.3 OUTER handler (M1) with the primary and rollback failures preserved in the exception chain; a rollback failure inside `_rollback_confirmed(...)` is returned as `(False, rollback_failure)` and takes the same discard outcome there, with the caller's `StoreError` chained `from` the rollback failure and the freshness sentinel preserved as its implicit `__context__`. In neither sub-case is the blocked-event transaction attempted (§8 item 143).

- Blocked event FK parent → inside that second `BEGIN IMMEDIATE` transaction the incident row is re-queried on the same connection/transaction, and `AuditEvent.incident_id` is taken from that in-transaction result: the canonical stored ID when present, `None` when absent, in which case the attempted identifier survives only in the bounded non-relational `requested_incident_id` detail (R3.1-C). The stale creation-time existence fact is never used. The same sealed `AuditEvent` remains the single source of every projection, and the blocked event is always attributed to the mandatory trusted `ActorContext`.

- Blocked actor → attribution is mandatory. A missing trusted actor fails closed at coordinator entry: no fallback actor is synthesized, no unattributed event is written, and no blocked-event commit is claimed (R3.1-C).

- If audit append/commit fails → roll back, fail the operation; never claim an event was recorded. This applies on every path, under the single §6.3 OUTER `sqlite3.OperationalError` handler (M1), whose `try` encloses B0, the creation transaction, and the blocked-event transaction — so it also catches failures a sibling handler on the creation `try` could never catch: a B0 preliminary-SELECT failure (§8 item 140; autocommit read, `in_transaction` false, no rollback attempted, zero mutation) and failures inside the `proposal_blocked` recovery transaction (§8 items 141–142). Classification is the §7.4 rule throughout (primary 5 `SQLITE_BUSY` / 6 `SQLITE_LOCKED` / otherwise generic `StoreError`; missing Python 3.11+ metadata never guessed from message text); rollback is attempted only when `connection.in_transaction` is true; primary and rollback failures are both preserved for diagnosis; an uncertain rollback discards the connection and never attempts the blocked-event transaction. A blocked result is returned **only** after the blocked audit transaction's COMMIT succeeds; on a blocked COMMIT failure the handler inspects `in_transaction`, rolls back only if still active, raises the classified `StoreError`, and never claims the uncertain commit succeeded (§8 item 142).

- Prose (Sections 3.5/3.7), this pseudocode, the Section 5.4 event inventory, and Section 8 agree: replay and conflict events ARE emitted on every replay/conflict path. There is no replay-or-conflict path that omits its event. A persisted-integrity failure is not a replay/conflict path: it emits neither event and fails the transaction.



### 6.5 Invariants



- Same scope/key/payload replays the original proposal even if source state changed; no duplicate snapshot/proposal/row.

- Same scope/key/different payload → stable conflict; no existing proposal ID in a success-shaped return. This classification is available only after the R3.3-A record-to-proposal payload binding and the complete A–F stored-source checks, including the R3.4-A semantic bindings, pass; a corrupt row or chain fails closed instead.

- Different scope → different key hash (`s1` ≠ `s2`); key hash independent of payload hash.

- Every `OperationIntent` semantic-field change changes `request_payload_sha256`.

- No raw key in any DB column, audit detail, log, trace, return value, or raised error.

- **Replay binding (R3.1-B):** a persisted row is replayed only when its key digest equals the looked-up key, its Pydantic-validated `scope` (read from the SQL column `scope`) equals the coordinator-derived `expected_scope`, and its `linked_resource_type` is `proposal`. Any mismatch fails closed — never a replay, never a payload conflict.

- **Proposal scope binding (R3.2-C):** the validated proposal linked by an ACTIVE record must satisfy `proposal.incident_id == expected_scope.resource_scope`. A fully valid proposal/snapshot chain for a different incident is a persisted-integrity failure: it fails closed with no replay event, and is never treated as a replay or a payload conflict.

- **Idempotency column mapping (R3.2-A):** the scope value lives only in the DDL column `scope`; no read, insert, projection, or helper references `scope_json`, and the fast pre-check reads only row existence.

- **Payload/proposal binding (R3.3-A):** an ACTIVE record is replay-eligible only when `record.request_payload_sha256 == canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")`. The recomputation uses the fully validated intent, the exact pinned helper signature, and no extra arguments. A mismatch fails closed with no replay event and no conflict event, and no incoming payload is compared before this binding passes.

- **Snapshot projection integrity (R3.3-B):** replay is permitted only after all three persisted `*_body_sha256` values equal `hashlib.sha256(<exact stored TEXT>.encode("utf-8")).hexdigest()`, all three persisted format-version columns equal the corresponding `SourceSnapshotReference.digests` fields, all three legacy digests were recomputed with their original Phase 0.25/0.26/0.27 semantics and match both the columns and the reference, every reference field matches its stored row, and only then the aggregate envelope matches. No literal version is injected, no body is reserialized for the additive check, and no aggregate pass substitutes for a component check.

- **Source-body identity binding (R3.4-A):** replay is permitted only after the three validated bodies also agree with the persisted snapshot row: every embedded `incident_id` equals `srow.incident_id`; `evidence.incident.version` and `evidence.incident.status` equal the captured `srow.incident_version`/`srow.incident_status`; every embedded format version equals its persisted column and the pinned supported constant (`EVIDENCE_FORMAT_VERSION`, `INVESTIGATION_FORMAT_VERSION`, `REMEDIATION_PLAN_FORMAT_VERSION`); and the investigation→evidence and plan→evidence/investigation digest cross-links hold. These comparisons use the persisted capture only — never the incident's current version/status, and never a fresh `incidents` read. A re-sealed body set belonging to another incident fails closed with no replay and no conflict.

- **Blocked-event FK parent (R3.1-C):** the blocked event's `incident_id` is derived from an `incidents` re-query executed inside the same transaction that inserts the event; no existence fact observed in an earlier transaction is reused.

- **Tombstone/retention:** Phase 0.28.2 performs no idempotency GC and does not delete proposals (Section 5.3); a referenced proposal cannot be deleted (`ON DELETE RESTRICT`), so this phase never tombstones by deletion. Future compaction semantics are a deferred owner decision. A `TOMBSTONE` row, if one ever exists, rejects key reuse (classified at step 2a, deliberately before ACTIVE-record validation).

---

## 7. Transaction and Migration Algorithms



### 7.1 Transaction boundaries



- **`BEGIN IMMEDIATE`** is the write transaction boundary. It acquires a reserved write lock immediately and may return `SQLITE_BUSY` if another writer is active.

- **`BEGIN DEFERRED`** is the read transaction boundary: every statement sees one snapshot; without this, each `SELECT` would be its own implicit transaction and a concurrent commit could land between them, so a detail response could mix an incident row from one version with events from another. A deferred transaction takes its read snapshot at the first read and holds it until `COMMIT`, which is exactly the coherence a detail response needs.

- **SQLite does not provide multiple simultaneous writers or distributed/multi-node guarantees.** Only one writer can hold the lock at a time.

- **Transactions do not nest.** A migration runner must not call a method that starts its own `BEGIN IMMEDIATE` inside an already-open transaction. Use `SAVEPOINT` only when actual nested units are required.

### 7.2 Migration runner algorithm (reference to Section 3.8)



Section 3.8 is the sole authoritative migration algorithm. This section does not duplicate it. In brief: `with self._connect() as connection:`, verify `PRAGMA foreign_keys == 1` and probe `json_valid('{}')` before DDL, then one transaction owner `with self._write(connection):` inside which the version is read after the writer lock, `if current_version == 0` handles empty/recognized-0.27 → stamp 1, a second independent `if current_version == 1` (not `elif`) applies the additive DDL → stamp 2 so fresh v0 reaches v2 in one invocation, `elif current_version != 2` fails closed on future versions, and full schema verification + the capability-probed FK gate (§7.6) + `user_version == 2` all run inside the transaction **before** COMMIT. Busy/COMMIT-failure semantics: bounded 5-second timeout, roll back an active transaction, bounded `StoreError`, no DDL retry, no manual `user_version` reset after rollback.

### 7.3 Rollback specification



If a migration fails partway through:

1. **Roll back DDL changes**: The migration must be structured so that all DDL statements within the transaction can be rolled back by SQLite `ROLLBACK`.

2. **No manual user_version reset needed**: Because `PRAGMA user_version` changes are part of the same `BEGIN IMMEDIATE`/`COMMIT` transaction, a `ROLLBACK` automatically restores the pre-migration value.

3. **Test requirement**: A test verifies "failed migration rollback of DDL and version value" — after a deliberate DDL failure, `user_version` is correctly restored to its pre-migration value and the database retains its exact valid pre-migration schema; a subsequent retry can migrate successfully.



### 7.4 Schema validation (what the migration runner checks)



**Error classification for `sqlite3.OperationalError` (Remediation F2)**: `sqlite3.OperationalError` is **not** synonymous with `SQLITE_BUSY`. SQLite-originated exceptions expose `sqlite_errorcode` and `sqlite_errorname` from Python 3.11 onward.

Primary code = `errorcode & 0xFF` (extended codes carry the primary code in the low byte: e.g. `SQLITE_BUSY_SNAPSHOT = 517 = 0x205`, primary 5; `SQLITE_LOCKED_SHAREDCACHE = 262 = 0x106`, primary 6):
- Primary `5` (SQLITE_BUSY, incl. `BUSY_RECOVERY`/`BUSY_SNAPSHOT`/`BUSY_TIMEOUT`): lock/busy contention. Bounded timeout policy applies (`BUSY_TIMEOUT_SECONDS = 5.0`, `store.py:47`): never retry DDL inside a partially completed transaction; if `connection.in_transaction`, `ROLLBACK`, then raise bounded `StoreError` describing lock contention/timeout.
- Primary `6` (SQLITE_LOCKED, incl. `LOCKED_SHAREDCACHE`/`LOCKED_VTAB`): a distinct locking/connection-use condition (same-connection contention). It is **not** labelled a busy timeout; raise bounded `StoreError` describing a locked-database/connection-use failure, roll back any active transaction, and do not apply busy-retry semantics.
- Any other `OperationalError` (no/unknown code, or a different primary code): propagate as a generic bounded storage/migration `StoreError` that does not claim lock contention; include no invented exception type (existing hierarchy: `StoreError`, `store.py:160`).
- Missing result-code metadata: conservative generic classification only; never infer `BUSY` from the exception class or message text.

The migration pseudocode's outer handler and the Section 6 coordinator handler must both apply this classification instead of unconditionally reporting a "busy timeout".

**Coordinator application (M1).** The §6.3 coordinator handler that applies this classification is a single OUTER `except sqlite3.OperationalError` whose `try` encloses the complete coordinator database lifecycle inside the one `with self._connect()` block: the B0 preliminary idempotency SELECT, the creation transaction (`BEGIN IMMEDIATE`, body, COMMIT), freshness-rollback confirmation, and the separate blocked-event transaction (`BEGIN IMMEDIATE`, body, COMMIT). It is deliberately not a sibling of the creation `try`, because a sibling handler cannot catch B0 failures raised before that `try` or failures raised inside the `except _CreationFreshnessFailure` handler that runs the blocked-event transaction. For every `sqlite3.OperationalError` reaching it — B0, creation, rollback, blocked INSERT, or any COMMIT — the handler: classifies by primary code (`errorcode & 0xFF`: 5 `SQLITE_BUSY`, 6 `SQLITE_LOCKED`, otherwise generic `StoreError`; missing Python 3.11+ metadata is never guessed from exception type or message text, and no new exception class is introduced); attempts `ROLLBACK` only when `connection.in_transaction` is true at that moment (so a B0 autocommit read or a failed `BEGIN IMMEDIATE` normally triggers no rollback attempt, while a failed COMMIT is inspected and rolled back only if the transaction is still active); preserves the primary failure and any rollback failure together in the exception chain for internal diagnosis; and always raises the classified `StoreError`, never returning a created/replay/conflict/blocked result on a failure path. An uncertain rollback discards the connection (closed, never reused) and the blocked-event transaction is never attempted on it. `ProposalBlockedResult` may be returned only after the blocked-event transaction's COMMIT has succeeded; a failed or uncertain COMMIT is never claimed as success. Acceptance specifications: §8 items 140–143.

After applying DDL, the runner must validate:

- All expected columns exist in each table

- All expected indexes exist

- All expected foreign keys exist and reference correct tables

- All expected unique constraints exist

- All CHECK definitions match the Section 5 DDL

- Foreign-key validation reports **zero violations** through the capability-probed gate in §7.6 (no reliance on an unsupported PRAGMA returning an empty result); `PRAGMA user_version == 2`

- Incompatible DDL raises a clear error; the migration does not silently proceed (inside the transaction, before COMMIT)

**Integrity-check policy (R3-E, explicit)**: `PRAGMA integrity_check` is **not** a routine Phase 0.28.2 migration/schema-verification gate. The mandatory migration gates are: exact schema-shape verification (see §7.5 schema-inspection method), FK validation returning zero violations through the capability-probed gate (§7.6), and `PRAGMA user_version == 2` — all before COMMIT. `PRAGMA integrity_check` is a low-level, database-wide consistency check (index/page/UNIQUE/CHECK/NOT NULL structure); it does **not** report foreign-key violations and may scan the full database. It is documented here as a **separate operator/diagnostic operation**, not a condition this migration pseudocode enforces. Do not conflate it with `PRAGMA foreign_key_check`, which is the FK-violation gate when that pragma is positively supported (otherwise the §7.6 fallback is the gate).



### 7.5 Migration helper contracts (Remediation E.2)

The following five design contracts are referenced from §3.8 and §7.4. They are design specifications for the migration pseudocode; they do not claim that these functions already exist in the product code.

#### 1. `is_database_empty(connection: sqlite3.Connection) -> bool`

- Read-only; called only after the connection has foreign-key/busy-timeout configuration and after the migration writer transaction has started.
- Returns **True** only when there are no application-owned tables, indexes, views, or triggers in `main.sqlite_master`; account for SQLite-internal objects such as `sqlite_sequence` and autoindexes without mistaking them for application objects. The exact internal-object treatment used by the compatibility helpers is the §7.6.3 contract: `sqlite_sequence` is the only allowed internal table, autoindexes are `type='index'` rows, and any other `sqlite_*` table fails closed.
- Must **not** use a broad `NOT LIKE 'sqlite_%'` predicate as the only proof that a database is empty if that would ignore an internal object that signals prior application DDL; define the exact allowed internal-object treatment. The safest acceptable behavior is to **fail closed** when the file contains ambiguous internal schema state.
- Any unexpected user object means **not empty**; it must then pass the exact Phase 0.27 schema validator or the migration fails closed.
- No mutation, no transaction opening, no SQL script execution.

#### 2. `validate_baseline_schema(connection: sqlite3.Connection) -> None`

- Read-only postcondition checker called after fresh bootstrap executes the pinned `SCHEMA_STATEMENTS` and before setting/accepting version 1.
- Verifies the exact four original table definitions (`telemetry_observations`, `incidents`, `alerts`, `incident_events`), their column order/declared type/nullability/default/PK semantics, checks, unique constraint, foreign keys and seven named explicit indexes listed in the helper inventory below.
- Verifies no extra application tables/views/triggers/indexes and allows only SQLite-generated internal objects required by those definitions.
- Raises existing `StoreError` (or a clearly documented schema-mismatch subclass only if one already exists in the baseline; do **not** invent a production exception class) on any mismatch. **Never** repairs or modifies.

**Expected baseline schema inventory:**
- Tables: `telemetry_observations`, `incidents`, `alerts`, `incident_events` (in that column order).
- Indexes: `idx_telemetry_observed_at`, `idx_telemetry_service_observed_at`, `idx_incidents_updated_at`, `idx_incidents_service_updated_at`, `idx_incidents_status_updated_at`, `idx_alerts_incident`, `idx_incident_events_sequence`.
- FK: `alerts.incident_id → incidents.incident_id` with default NO ACTION; `incident_events.incident_id → incidents.incident_id` with default NO ACTION.
- No FK on `trigger_observation_id` or `observation_id`.
- CHECK constraints as declared in the pinned `SCHEMA_STATEMENTS` (see Section 3.3).

#### 3. `validate_phase_0_27_schema_shape(connection: sqlite3.Connection) -> bool`

- Read-only recognizer for an unversioned, already-populated Phase 0.27 database (the pre-`user_version` migration case).
- Returns **True** only if the whole existing operational schema exactly matches the source-grounded Phase 0.27 schema inventory below. It must **reject** partial tables, extra application objects, missing indexes, wrong column order/affinity/nullability/defaults, wrong CHECK/UNIQUE/FK definitions, unexpected triggers/views, and inconsistent internal schema evidence.
- Does **not** mutate and does **not** "repair" the old database. Any exception while inspecting schema is **not** converted to **True**; fail closed with a migration error.

**Expected Phase 0.27 schema inventory:**
- Tables and column order/declared type/nullability/default/PK: `telemetry_observations` (observation_id TEXT PRIMARY KEY, observed_at TEXT NOT NULL, service_name TEXT NOT NULL, window_seconds REAL NOT NULL, request_count INTEGER NOT NULL, error_count INTEGER NOT NULL, error_rate_pct REAL NOT NULL, avg_latency_ms REAL NOT NULL, avg_success_latency_ms REAL NULL, avg_error_latency_ms REAL NULL, source_run TEXT NULL, received_at TEXT NOT NULL), `incidents` (incident_id TEXT PRIMARY KEY, service_name TEXT NOT NULL, severity TEXT NOT NULL CHECK IN ('low','medium','high','critical'), status TEXT NOT NULL CHECK IN ('OPEN','INVESTIGATING','ESCALATED','RESOLVED'), trigger_alert_id TEXT NOT NULL, trigger_condition TEXT NOT NULL, trigger_summary TEXT NOT NULL, trigger_observation_id TEXT NULL, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, version INTEGER NOT NULL CHECK (version >= 1)), `alerts` (alert_id TEXT PRIMARY KEY, status TEXT NOT NULL CHECK IN ('firing','resolved'), service_name TEXT NOT NULL, severity TEXT NOT NULL CHECK IN ('low','medium','high','critical'), condition TEXT NOT NULL, summary TEXT NOT NULL, fired_at TEXT NOT NULL, observation_id TEXT NULL, labels TEXT NOT NULL, incident_id TEXT NULL REFERENCES incidents(incident_id) with default NO ACTION, first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL), `incident_events` (event_id INTEGER PRIMARY KEY AUTOINCREMENT, incident_id TEXT NOT NULL REFERENCES incidents(incident_id) with default NO ACTION, sequence INTEGER NOT NULL CHECK (sequence >= 1), event_type TEXT NOT NULL, status_before TEXT NULL, status_after TEXT NOT NULL, actor TEXT NOT NULL CHECK IN ('system','operator'), reason TEXT NULL, created_at TEXT NOT NULL, metadata TEXT NOT NULL). Table UNIQUE constraint (incident_id, sequence).
- Indexes: `idx_telemetry_observed_at` on telemetry_observations(observed_at DESC, observation_id DESC), `idx_telemetry_service_observed_at` on telemetry_observations(service_name, observed_at DESC, observation_id DESC), `idx_incidents_updated_at` on incidents(updated_at DESC, incident_id DESC), `idx_incidents_service_updated_at` on incidents(service_name, updated_at DESC, incident_id DESC), `idx_incidents_status_updated_at` on incidents(status, updated_at DESC, incident_id DESC), `idx_alerts_incident` on alerts(incident_id), `idx_incident_events_sequence` on incident_events(incident_id, sequence).
- FK: `alerts.incident_id → incidents.incident_id` with default NO ACTION; `incident_events.incident_id → incidents.incident_id` with default NO ACTION. No FK on `trigger_observation_id` or `observation_id`.
- CHECK constraints as declared in the pinned SCHEMA_STATEMENTS.

#### 4. `apply_0_28_2_additive_migration(connection: sqlite3.Connection) -> None`

- Executes exactly the four additive table definitions in §5 (source_snapshots, operation_proposals, request_idempotency, execution_audit_events) plus their explicitly named indexes and the two append-only audit triggers; do **not** modify any Phase 0.27 table or data.
- Does **not** call `_connect`, `_write`, `BEGIN`, `COMMIT`, or any helper that opens its own transaction. The caller owns the one `IncidentStore._write(connection)` transaction.
- `CREATE ... IF NOT EXISTS` may make an existing object a no-op; therefore it must be followed by `verify_schema` and **never** treated as proof that the existing object is correct.
- No version stamping; `_migrate` owns all `PRAGMA user_version` changes.

#### 5. `verify_schema(connection: sqlite3.Connection) -> None`

- Read-only postcondition checker for the complete expected Phase 0.28.2 version-2 schema: the exact Phase 0.27 baseline plus all four additive tables, every named index, the two audit append-only triggers, and all declared column/check/unique/FK relationships.
- Validates all required SQL object types/names, table layouts, indexes and their column/order/unique/partial properties, FKs/actions, and CHECK/trigger definitions. **No** additional unrecognized application objects are silently accepted.
- Index verification consumes the §7.6.2 `IndexDefinition` for every pinned index and compares **all** fields exactly against the pinned inventory: owning table, ordered key columns, per-column direction, per-column collation, `unique`, `partial`, and WHERE tokens. Both runtime paths return that same field set, and a required index absent from the pinned inventory fails closed rather than being accepted uncompared.
- The FK fallback's table enumeration uses the §7.6.3 `application_tables` contract (pinned eight-table inventory plus the single allowed `sqlite_sequence` internal object); an unexpected table is a schema mismatch, never a skipped table.
- The mandatory migration gates before COMMIT are: `verify_schema` shape checks, FK validation returning zero violations through the capability-probed gate (§7.6), and `PRAGMA user_version == 2`. `PRAGMA integrity_check` is **not** a required gate here (see §7.4 policy); if an operator runs it, it is a separate diagnostic and must not be conflated with the FK-violation gate.
- Index and FK inspection inside `verify_schema` follows the exact §7.6 capability protocol: positive result-shape detection first, documented fallback second, fail closed on anything that cannot be proven. An unsupported pragma that is silently ignored must never be read as "zero findings".
- Raises `StoreError` on a mismatch; **no** repair, **no** data transformation, **no** mutation.

**Schema-inspection method (R3-E, implementable and read-only)**: The helpers prove shape without mutating the database, using only SQLite-supported mechanisms:

- Enumerate `main.sqlite_master` (`type`, `name`, `tbl_name`, `sql`) to inventory tables, indexes, views, and triggers, and to read the stored `CREATE TABLE` / `CREATE INDEX` / `CREATE TRIGGER` SQL for CHECK, UNIQUE, AUTOINCREMENT, index column order/direction/collation/partial predicate, and trigger semantics not fully exposed by PRAGMAs. **`main.sqlite_master` is the catalog this design uses** — the historical spelling for the schema table, valid across the entire Python 3.10 SQLite range. `main.sqlite_schema` (the newer alias spelling) is **not** the compatibility path and must not be relied on here.
- `PRAGMA table_info(table_name)` for ordered visible columns, declared type, not-null flag, default, and primary-key position.
- Index inspection is **capability-probed** (§7.6): `PRAGMA index_xinfo(index_name)` is used only after positive detection of its expected result shape; otherwise `PRAGMA index_list(table_name)` + `PRAGMA index_info(index_name)` are used together with the stored `CREATE INDEX` SQL from `main.sqlite_master`. `index_list` is validated against its three mandatory columns (`seq`, `name`, `unique`), with `origin`/`partial` treated as optional metadata read by name only, so the fallback is valid on runtimes that predate SQLite 3.8.9.
- `PRAGMA foreign_key_list(table_name)` for FK targets, actions, and the composite column mapping needed by the §7.6 fallback.
- Do **not** depend on `PRAGMA table_list` or `table_xinfo`; the project does not pin a minimum SQLite runtime in `pyproject.toml`, so no helper may assume those pragmas exist. Their absence is not detectable by "no rows" — see §7.6.

`is_database_empty()` must not use `name NOT LIKE 'sqlite_%'` as the sole proof of emptiness. It distinguishes an actually empty application schema from internal SQLite objects legitimately produced by known ARES DDL (`sqlite_sequence` for the `AUTOINCREMENT` table, and autoindexes backing `UNIQUE`/`PRIMARY KEY` constraints). Ambiguous or unexpected internal schema state fails closed; an object is never treated as harmless merely because its name starts with `sqlite_`.

---

### 7.6 SQLite runtime compatibility protocol (R3.1-A; index and helper contracts refined by R3.2-B/R3.2-D)

**Policy statement.** The project does **not** pin a minimum SQLite runtime (`pyproject.toml`), and this revision does not introduce one: `requires-python` is unchanged, no global SQLite minimum is declared or implied, and no helper may assume a pragma that has not been positively detected. Python 3.10's `sqlite3` module requires SQLite **3.7.15** or newer; that is the widest runtime assumption this design makes. Against that floor:

> **Qualification (later remediation - historical floor; Python support decision recorded).** The 3.7.15 figure above is the CPython **3.10** build requirement recorded during the original rounds; it is historical context for the fallback design, not a current recommendation. Python 3.10 reached end-of-life on 2026-10-01 (final release 3.10.22), and the owner-recorded Python support-floor decision (new §7.6.6; authorization-proposal Choice 6) accepts a `>=3.13` project floor. CPython 3.13's `sqlite3` documentation states the extension requires SQLite **3.15.2** or newer to build (<https://docs.python.org/3.13/library/sqlite3.html>, accessed 2026-12-12). That CPython build fact is **not** an ARES project-wide SQLite minimum: it neither records nor approves the separate SQLite-minimum decision (still UNAPPROVED, §7.6.5), does not authorize changing the SQLite policy, and does not narrow §7.6 detection/fallbacks by itself. Regardless of the accepted Python support floor, §7.6 positive detection and fail-closed behavior remain required.

| Capability | Availability | Design consequence |
|---|---|---|
| `PRAGMA foreign_key_check` | not available at 3.7.15; added in SQLite **3.7.16** | cannot be assumed; fallback required (§7.6.3) |
| `PRAGMA index_xinfo` | added in SQLite **3.8.9** | cannot be assumed; fallback required (§7.6.2) |
| `PRAGMA index_info`, `PRAGMA index_list`, `PRAGMA table_info`, `PRAGMA foreign_key_list` | present before the 3.7.15 floor | usable as the compatibility path |
| `sqlite_master` (schema table) | historical name, available throughout the range | **used** by this design |
| `sqlite_schema` (schema table) | newer alias spelling | **not used** — not the compatibility path |
| `PRAGMA table_list`, `PRAGMA table_xinfo` | newer | **not used** — never assumed |
| `json_valid()` | build-dependent (`SQLITE_OMIT_JSON`); default from 3.38.0 | detected by the existing feature probe before DDL (§3.8) |

**The detection rule.** SQLite **silently ignores unknown PRAGMAs**. Issuing a PRAGMA and observing zero rows therefore proves nothing: an ignored pragma and a supported pragma over an empty table are indistinguishable if you only count rows. Every capability below is detected by **positive inspection of the returned cursor metadata / result shape**, never by "it did not raise" and never by "it returned rows".

```python
INDEX_XINFO_COLUMNS       = ("seqno", "cid", "name", "desc", "coll", "key")
INDEX_INFO_COLUMNS        = ("seqno", "cid", "name")
INDEX_LIST_REQUIRED       = ("seq", "name", "unique")            # every runtime from the 3.7.15 floor
INDEX_LIST_OPTIONAL       = ("origin", "partial")                # added with index_xinfo in 3.8.9
INDEX_LIST_EXPLICIT_ORIGIN = "c"                                  # CREATE INDEX-created explicit index
FOREIGN_KEY_CHECK_COLUMNS = ("table", "rowid", "parent", "fkid")
FOREIGN_KEY_LIST_REQUIRED = ("id", "seq", "table", "from", "to",
                             "on_update", "on_delete", "match")

def _result_columns(cursor) -> tuple[str, ...]:
    return tuple(column[0] for column in (cursor.description or ()))

def pragma_supported(connection, sql: str, expected_columns: tuple[str, ...]) -> bool:
    """Positive support detection by RESULT SHAPE only.

    Unknown PRAGMAs are silently ignored, so neither "it did not raise" nor "it returned
    zero rows" is evidence of support. Only an exact column-shape match is.
    """
    try:
        cursor = connection.execute(sql)
    except sqlite3.OperationalError:
        return False
    return _result_columns(cursor) == expected_columns
```

A shape match proves **capability**, not data: a supported pragma over a table with no rows also returns zero rows. Conversely, a **shape match with zero rows for an object that is required to exist is an error**, not an empty success (see the index and FK paths below).

**Shared helper and type contracts (R3.2-D).** Every identifier used by the pseudocode below is defined in this protocol, or is an existing contract named here exactly. These are design contracts for read-only inspection helpers: they do not claim to exist in the product code, and none of them writes, opens a transaction, executes DDL, executes a migration, or mutates the database.

| Identifier | Defined in | Role |
|---|---|---|
| `_result_columns`, `pragma_supported` | this subsection | positive result-shape capability detection |
| `quote_identifier` | this subsection | single quoting rule for every interpolated schema identifier |
| `SchemaObject`, `read_schema_catalog`, `read_schema_catalog_object`, `read_schema_catalog_sql` | §7.6.1 | exact `main.sqlite_master` reads |
| `IndexDefinition`, `ParsedCreateIndex`, `parse_create_index_sql`, `inspect_index_definition`, `_require_index_list_entry`, `_index_definition`, `_collations_agree`, `_ident_equal`, `_inspect_index_without_xinfo` | §7.6.2 | complete index verification on both runtime shapes |
| `application_tables`, `ForeignKeyViolation`, `select_foreign_key_validation_strategy`, `collect_foreign_key_violations`, `_foreign_key_fallback_violations`, `_parent_primary_key_columns`, `_null_exempt_violation_count` | §7.6.3 | FK validation on both runtime shapes |

```python
def quote_identifier(identifier: str) -> str:
    """Quote exactly one schema identifier for interpolation into a PRAGMA or catalog read.

    Trust boundary: the value MUST already come from validated schema metadata (a PRAGMA or
    main.sqlite_master row) or from a pinned inventory — never from request input, a client
    header, an audit detail, or any caller-supplied string. The function performs no name
    rewriting: it wraps the identifier in double quotes and doubles interior double quotes,
    which is SQLite's own identifier-quoting rule and is safe for every character. A non-str
    or empty identifier raises StoreError; nothing is stripped, case-folded, truncated, or
    split, and the returned text is used only inside the fixed PRAGMA/SELECT forms below.
    """
    if not isinstance(identifier, str) or not identifier:
        raise StoreError("schema identifier must be a non-empty string")
    return '"' + identifier.replace('"', '""') + '"'
```

#### 7.6.1 Schema catalog: `main.sqlite_master`

All schema introspection reads `main.sqlite_master` (`type`, `name`, `tbl_name`, `sql`). `main.sqlite_master` is the historical spelling of the schema table and exists on every runtime in the supported Python 3.10 range; `main.sqlite_schema` is a newer alias spelling and is **not** used anywhere in the migration or verification path. Only the `main` schema is read: objects in `temp` are not part of the migrated application schema, so no `temp.sqlite_master` access is required by this design (if a future phase needs it, it must be an explicitly scoped `temp.sqlite_master` read, and that is a new design decision).

```python
class SchemaObject(NamedTuple):
    # Exactly the four selected columns of main.sqlite_master. No renaming, no defaults.
    type: str            # 'table' | 'index' | 'view' | 'trigger'
    name: str            # exact stored object name
    tbl_name: str        # owning table for indexes/triggers; same as name for tables/views
    sql: str | None      # stored CREATE text; NULL for autoindexes and other implicit objects

def read_schema_catalog(connection) -> tuple[SchemaObject, ...]:
    cursor = connection.execute(
        "SELECT type, name, tbl_name, sql FROM main.sqlite_master"
    )
    return tuple(SchemaObject(*row) for row in cursor.fetchall())

def read_schema_catalog_object(connection, object_type: str, name: str) -> SchemaObject | None:
    """Read one main.sqlite_master object by exact type and name.

    Read-only. Only the `main` schema is read. Returns None when no row has that exact type and
    name; returns the row (including a NULL `sql`) otherwise. Callers must still check
    `tbl_name` ownership and `sql` presence themselves — this helper never invents either.
    Both parameters are pinned literals or pinned inventory names, never request input.
    """
    cursor = connection.execute(
        "SELECT type, name, tbl_name, sql FROM main.sqlite_master "
        "WHERE type = :type AND name = :name",
        {"type": object_type, "name": name},
    )
    row = cursor.fetchone()
    return None if row is None else SchemaObject(*row)

def read_schema_catalog_sql(connection, object_type: str, name: str) -> str | None:
    """Return the stored `sql` text for one object, or None when the row/SQL is absent.

    Thin read-only delegation to read_schema_catalog_object; it never fabricates, normalizes,
    or reconstructs SQL. A NULL `sql` (an implicit object such as an autoindex) and a missing
    row both return None, so a caller that requires stored SQL must fail closed on None.
    """
    obj = read_schema_catalog_object(connection, object_type, name)
    return None if obj is None else obj.sql
```

The catalog read is the only schema-catalog authority used by this protocol. No helper reads `main.sqlite_schema`, `temp.sqlite_master`, or `PRAGMA table_list`/`table_xinfo`.

#### 7.6.2 Index inspection: probe `index_xinfo`, else `index_list` + `index_info` + stored SQL

**Runtime shapes and the corrected mandatory check (R3.2-B).** `PRAGMA index_list(table)` has returned exactly three columns — `seq`, `name`, `unique` — on every runtime from the Python 3.10 floor through SQLite 3.8.8. SQLite 3.8.9 added `origin` and `partial` to `index_list` in the same release that added `index_xinfo`, so a runtime without `index_xinfo` also reports the three-column shape. The mandatory shape is therefore the three columns that exist everywhere: `INDEX_LIST_REQUIRED = ("seq", "name", "unique")`. `origin` and `partial` are **optional metadata**, located by column name in `cursor.description` and used only when present; they are never required, never read positionally, and their absence is never interpreted as `partial = False` or as an implicit-index origin. The explicit-index origin and the partial status are therefore derived from the validated `main.sqlite_master` row and the bounded `CREATE INDEX` parser below — which is also why the named ARES indexes require their stored `CREATE INDEX` SQL to exist: absent, unparseable, over-bound, or disagreeing SQL fails closed. On that older shape, `origin = 'c'` is proven by the presence of a parsed `CREATE [UNIQUE] INDEX` statement in the validated catalog row (an autoindex has NULL stored SQL and fails closed), and `partial` is proven by the parsed `WHERE` clause — never by the absence of a `partial` column.

**When `index_xinfo` is supported** (positive shape match): it supplies key-column identity and ordering (`key`), sort direction (`desc`), and collation (`coll`), all of which are then cross-checked against the parsed stored SQL — not used for the partial flag alone.

**When it is not supported**: `index_info` alone exposes only `seqno`, `cid`, `name`, so it cannot express `DESC`, `COLLATE`, or a partial predicate; `index_list` supplies identity and uniqueness. Direction, collation, uniqueness agreement, and any partial predicate are therefore derived from the stored `CREATE INDEX` SQL in `main.sqlite_master` and compared against both `index_info` and the pinned ARES definitions.

**One `IndexDefinition` for both paths (R3.2-B / R3.2-D).** Both branches construct the identical field set through the same helper, after agreement has been independently proven; `verify_schema` compares every field against the pinned inventory, and a field that cannot be compared is a failure, never an assumed match.

```python
@dataclass(frozen=True)
class IndexDefinition:
    table_name: str                              # owning table, proven by index_list + tbl_name
    index_name: str                              # exact requested/pinned index name
    key_columns: tuple[str, ...]                 # ordered, from index_xinfo or index_info
    directions: tuple[str, ...]                  # "ASC" | "DESC", one per key column
    collations: tuple[str | None, ...]           # explicit COLLATE name, or None when absent
    unique: bool                                 # from index_list, cross-checked with stored SQL
    partial: bool                                # derived from the stored WHERE clause
    where_clause_tokens: tuple[str, ...] | None  # verbatim tokens, None when no WHERE clause

@dataclass(frozen=True)
class ParsedCreateIndex:
    index_name: str
    table_name: str
    unique: bool
    key_columns: tuple[str, ...]
    directions: tuple[str, ...]
    collations: tuple[str | None, ...]
    partial: bool
    where_clause_tokens: tuple[str, ...] | None

def parse_create_index_sql(stored_sql: str) -> ParsedCreateIndex:
    """Bounded, quote-aware parser for the known ARES CREATE INDEX forms only.

    Trust boundary: the argument MUST be a `sql` value read from a main.sqlite_master row with
    type='index' whose name and tbl_name already matched a pinned inventory entry. It is never
    request input, a caller-provided string, or a value from any schema other than `main`.

    Accepted grammar (one flat statement, no schema qualification, no expressions, no second
    statement):
        CREATE [UNIQUE] INDEX [IF NOT EXISTS] <index> ON <table>
            ( <column> [COLLATE <collation>] [ASC|DESC] {, ...} ) [WHERE <tokens>]

    Bounds and failure: input longer than 64 KiB, more than 4 096 tokens, more than 64 key
    columns, or any token sequence outside the grammar raises the existing bounded StoreError.
    The parser never returns a partial result, never rewrites or normalizes the input text,
    and never guesses. Quoted identifiers ('..', "..", `..`, [..]) are unquoted exactly once
    with doubled terminators collapsed; the resulting identifier values are what SQLite itself
    exposes through PRAGMA index_list/index_info. A single-quoted token in a *name* position is
    outside the accepted ARES grammar and fails closed (it is tokenized, never reinterpreted),
    while a single-quoted literal inside a WHERE expression is preserved verbatim in
    `where_clause_tokens`. `collations[i]` is None when the i-th key column has no explicit
    COLLATE clause; `where_clause_tokens` is the verbatim token sequence after WHERE.
    """
```

```python
def inspect_index_definition(connection, table_name: str, index_name: str) -> IndexDefinition:
    # Step 1 (BOTH branches, R3.2-B) — membership in index_list(table_name) is what proves the
    # index belongs to the requested table; index_xinfo(index_name) alone proves no ownership.
    # Uniqueness comes from the mandatory first three columns on every runtime.
    unique_flag, origin, pragma_partial = _require_index_list_entry(
        connection, table_name, index_name
    )

    # Step 2 (BOTH branches) — catalog ownership plus the authoritative stored definition.
    catalog = read_schema_catalog_object(connection, "index", index_name)
    if catalog is None or not _ident_equal(catalog.name, index_name):
        raise StoreError(f"no main.sqlite_master row for index {index_name}")
    if not _ident_equal(catalog.tbl_name, table_name):
        raise StoreError(
            f"index {index_name} is attached to {catalog.tbl_name}, not {table_name}"
        )
    if catalog.sql is None:
        # Covers autoindexes (stored SQL is NULL) and a missing definition alike.
        raise StoreError(f"no stored CREATE INDEX SQL for {index_name}")
    parsed = parse_create_index_sql(catalog.sql)     # bounded, quote-aware, fail-closed
    if not _ident_equal(parsed.index_name, index_name) or not _ident_equal(
        parsed.table_name, table_name
    ):
        raise StoreError(f"{index_name}: stored SQL names a different index or table")
    if parsed.unique != bool(unique_flag):
        raise StoreError(f"{index_name}: stored SQL and index_list disagree on uniqueness")
    if origin is not None and origin != INDEX_LIST_EXPLICIT_ORIGIN:
        raise StoreError(f"{index_name}: index_list origin is not an explicit CREATE INDEX")
    if pragma_partial is not None and bool(pragma_partial) != parsed.partial:
        raise StoreError(f"{index_name}: partial-index metadata disagrees with stored SQL")

    # Step 3 — modern branch: index_xinfo, positively shape-detected, then cross-checked against
    # the parsed stored SQL for key columns, order, direction, and collation — not only for the
    # partial predicate.
    xinfo_sql = f"PRAGMA index_xinfo({quote_identifier(index_name)})"
    if pragma_supported(connection, xinfo_sql, INDEX_XINFO_COLUMNS):
        rows = connection.execute(xinfo_sql).fetchall()
        if not rows:
            # Shape proved support, so an empty result means the index is not usable.
            raise StoreError(f"expected index {index_name} is missing")
        key_rows = sorted((row for row in rows if row[5] == 1), key=lambda row: row[0])
        if not key_rows or [row[0] for row in key_rows] != list(range(len(key_rows))):
            raise StoreError(f"{index_name}: index_xinfo key-column ordinals are not contiguous")
        xinfo_columns = tuple(row[2] for row in key_rows)
        xinfo_directions = tuple("DESC" if row[3] else "ASC" for row in key_rows)
        xinfo_collations = tuple(row[4] for row in key_rows)
        if xinfo_columns != parsed.key_columns:
            raise StoreError(f"{index_name}: stored SQL and index_xinfo disagree on key columns")
        if xinfo_directions != parsed.directions:
            raise StoreError(f"{index_name}: stored SQL and index_xinfo disagree on direction")
        if not _collations_agree(parsed.collations, xinfo_collations):
            raise StoreError(f"{index_name}: stored SQL and index_xinfo disagree on collation")
        # Return the parser-derived shape only AFTER the equality proofs above, so the two
        # branches return the SAME IndexDefinition values for the same persisted index.
        return _index_definition(table_name, index_name, parsed, unique=bool(unique_flag))

    return _inspect_index_without_xinfo(connection, table_name, index_name)


def _require_index_list_entry(connection, table_name: str, index_name: str):
    """Read index_list(table_name) once and prove identity, ownership, and uniqueness.

    Read-only. Mandatory shape is the three columns present on every supported runtime;
    optional origin/partial are read by NAME only when exposed and never trusted alone.
    Returns (unique_flag, origin_or_None, partial_or_None). A missing index, a shape mismatch,
    or an undocumented extra column fails closed.
    """
    listing = connection.execute(f"PRAGMA index_list({quote_identifier(table_name)})")
    columns = _result_columns(listing)
    if columns[:3] != INDEX_LIST_REQUIRED:
        raise StoreError("index_list result shape is not the documented SQLite shape")
    unexpected = tuple(
        column for column in columns
        if column not in INDEX_LIST_REQUIRED + INDEX_LIST_OPTIONAL
    )
    if unexpected:
        raise StoreError(f"index_list exposes undocumented columns {unexpected}")
    entry = next(
        (row for row in listing.fetchall() if _ident_equal(row[1], index_name)), None
    )
    if entry is None:
        raise StoreError(f"expected index {index_name} is missing from table {table_name}")
    origin = entry[columns.index("origin")] if "origin" in columns else None
    pragma_partial = entry[columns.index("partial")] if "partial" in columns else None
    return entry[2], origin, pragma_partial


def _index_definition(table_name, index_name, parsed, *, unique: bool) -> IndexDefinition:
    # The single construction point both branches use; field order/typing cannot drift between
    # the index_xinfo path and the fallback path.
    return IndexDefinition(
        table_name=table_name,
        index_name=index_name,
        key_columns=tuple(parsed.key_columns),
        directions=tuple(parsed.directions),
        collations=tuple(parsed.collations),
        unique=unique,
        partial=parsed.partial,
        where_clause_tokens=parsed.where_clause_tokens,
    )


def _ident_equal(left: str | None, right: str | None) -> bool:
    # SQLite compares identifiers ASCII case-insensitively; compare exactly the same way instead
    # of requiring byte-identical spelling. Every value here is schema metadata, never request
    # input. Non-ASCII identifiers are outside the pinned ARES inventory and fail closed.
    if left is None or right is None:
        return False
    try:
        return left.encode("ascii").lower() == right.encode("ascii").lower()
    except UnicodeEncodeError:
        raise StoreError("schema identifier contains non-ASCII characters; unsupported")


def _collations_agree(parsed_collations, xinfo_collations) -> bool:
    # A None entry means the stored CREATE INDEX has no COLLATE clause for that key column, so
    # the effective collation is the column's declared collation. Section 7.5 verifies the
    # pinned CREATE TABLE DDL exactly, and those columns declare no COLLATE, so the only
    # acceptable effective value is SQLite's default BINARY. An explicit COLLATE clause must
    # match index_xinfo exactly (collation names compare ASCII case-insensitively).
    if len(parsed_collations) != len(xinfo_collations):
        return False
    for parsed_name, xinfo_name in zip(parsed_collations, xinfo_collations):
        expected = "BINARY" if parsed_name is None else parsed_name
        if not _ident_equal(expected, xinfo_name):
            return False
    return True


def _inspect_index_without_xinfo(connection, table_name, index_name) -> IndexDefinition:
    # Step 1 — identity, owning table, and uniqueness from the mandatory three-column
    # index_list shape. Optional origin/partial metadata is read by column name only; on the
    # older three-column shape those facts come from the catalog row + stored SQL below.
    unique_flag, origin, pragma_partial = _require_index_list_entry(
        connection, table_name, index_name
    )

    # Step 2 — ordered key columns from index_info (available well below the 3.7.15 floor).
    info = connection.execute(f"PRAGMA index_info({quote_identifier(index_name)})")
    if _result_columns(info) != INDEX_INFO_COLUMNS:
        raise StoreError("index_info result shape is not the documented SQLite shape")
    info_columns = tuple(row[2] for row in sorted(info.fetchall(), key=lambda row: row[0]))
    if not info_columns:
        # Shape proved support; an empty key-column list for a required index is a failure.
        raise StoreError(f"index {index_name} exposes no key columns")

    # Step 3 — the properties index_info cannot express: DESC, COLLATE, the partial predicate,
    # the UNIQUE keyword, and the explicit-index form. All are derived from the validated
    # catalog row and the bounded parser, never inferred from an absent PRAGMA column.
    catalog = read_schema_catalog_object(connection, "index", index_name)
    if catalog is None or not _ident_equal(catalog.name, index_name):
        raise StoreError(f"no main.sqlite_master row for index {index_name}")
    if not _ident_equal(catalog.tbl_name, table_name):
        raise StoreError(
            f"index {index_name} is attached to {catalog.tbl_name}, not {table_name}"
        )
    if catalog.sql is None:
        raise StoreError(f"no stored CREATE INDEX SQL for {index_name}")
    parsed = parse_create_index_sql(catalog.sql)          # bounded, quote-aware, fail-closed
    if not _ident_equal(parsed.index_name, index_name) or not _ident_equal(
        parsed.table_name, table_name
    ):
        raise StoreError(f"{index_name}: stored SQL names a different index or table")

    # Step 4 — independent sources must agree before either is trusted.
    if tuple(parsed.key_columns) != info_columns:
        raise StoreError(f"{index_name}: stored SQL and index_info disagree on key columns")
    if parsed.unique != bool(unique_flag):
        raise StoreError(f"{index_name}: stored SQL and index_list disagree on uniqueness")
    if origin is not None and origin != INDEX_LIST_EXPLICIT_ORIGIN:
        raise StoreError(f"{index_name}: index_list origin is not an explicit CREATE INDEX")
    if pragma_partial is not None and bool(pragma_partial) != parsed.partial:
        raise StoreError(f"{index_name}: partial-index metadata disagrees with stored SQL")
    return _index_definition(table_name, index_name, parsed, unique=bool(unique_flag))
```

Both branches return the same `IndexDefinition` through `_index_definition(...)`, so the field set and the returned values are identical for the same persisted index; the modern path adds only the independent `index_xinfo` cross-checks before that construction, and the fallback adds the `index_info` cross-check. `verify_schema` compares the returned value **exactly** against the pinned inventory for that index name from Section 5 / Section 7.5 — owning table, key columns and their order, `ASC`/`DESC` per column, collation per column, uniqueness, partial status, and WHERE tokens. A missing pinned entry is itself a failure: an index that cannot be compared to a pinned definition is never accepted. Every pinned legacy and Phase 0.28.2 named index is non-unique, non-partial, and declares no `COLLATE` clause, so a `unique`, `partial`, or explicit-collation difference is a schema mismatch rather than an accepted variant.

**Bounded, quote-aware SQL comparison (required).** The stored `CREATE INDEX` text must not be normalized with a whitespace-stripping regex: such a rewrite can alter quoted identifiers or string literals and produce a false "match" against a different definition. Instead, a single-pass tokenizer with hard bounds is used:

1. **Bounds**: reject SQL longer than 64 KiB or producing more than 4 096 tokens; reject nesting/complexity beyond the flat `CREATE [UNIQUE] INDEX ... ON table (column [ASC|DESC|COLLATE name], ...) [WHERE expr]` shape the pinned ARES definitions use. Anything else is unparseable → fail closed.
2. **Quoting**: single-pass scanning that carries quote state for `'...'`, `"..."`, `` `...` ``, and `[...]`; doubled terminators (`''`, `""`, ` `` `, `]]`) stay inside the token; `--` line comments and `/* ... */` block comments are skipped only when not inside a quoted region. The tokenizer never rewrites the input and never re-emits it.
3. **Comparison**: the parsed `ParsedCreateIndex` key-column sequence, each column's optional `ASC`/`DESC` (default `ASC`), each column's optional `COLLATE <name>` (`None` when absent; default the column's declared collation, which the pinned definitions do not override), the `UNIQUE` keyword, and presence/absence of a `WHERE` clause are compared **exactly** against the pinned definition for that index name from Section 7.4/7.5, and independently against the other PRAGMA source (`index_info` in the fallback, `index_xinfo` in the modern path).
4. **Fail closed**: any parse failure, any uncomparable property, or any difference from the pinned definition is a `StoreError`. A property that cannot be proven is never assumed to match.

#### 7.6.3 Foreign-key validation: probe `foreign_key_check`, else `foreign_key_list` fallback

`PRAGMA foreign_key_check` is used only when its **four-column result shape** (`table`, `rowid`, `parent`, `fkid`) is positively detected. When it is supported, zero violation rows are required. When it is not, the documented fallback below runs over **every** foreign key in the baseline and the Phase 0.28.2 schema — not just the currently known `incidents` FK.

```python
def select_foreign_key_validation_strategy(connection) -> str:
    """Called BEFORE any DDL; fail closed if no strategy can prove FK integrity."""
    if pragma_supported(connection, "PRAGMA foreign_key_check", FOREIGN_KEY_CHECK_COLUMNS):
        return "foreign_key_check"
    # The fallback needs foreign_key_list plus resolvable parent keys on every FK. The probe
    # targets sqlite_master because that table always exists, so support detection does not
    # depend on which application tables a particular database happens to have.
    probe = connection.execute("PRAGMA foreign_key_list(sqlite_master)")
    if _result_columns(probe)[:8] != FOREIGN_KEY_LIST_REQUIRED:
        raise StoreError(
            "no supported foreign-key validation strategy on this SQLite runtime; "
            "migration aborted before DDL (unsupported capability)"
        )
    return "foreign_key_list_fallback"


def collect_foreign_key_violations(connection, *, strategy: str) -> list:
    if strategy == "foreign_key_check":
        return list(connection.execute("PRAGMA foreign_key_check").fetchall())  # must be empty
    if strategy == "foreign_key_list_fallback":
        return _foreign_key_fallback_violations(connection)
    raise StoreError("unknown foreign-key validation strategy; migration aborted")


# The eight tables of the fully migrated version-2 schema: the four Phase 0.27 baseline tables
# plus the four Phase 0.28.2 additive tables. A pinned inventory, not a name pattern.
APPLICATION_TABLE_INVENTORY = (
    "telemetry_observations",
    "incidents",
    "alerts",
    "incident_events",
    "source_snapshots",
    "operation_proposals",
    "request_idempotency",
    "execution_audit_events",
)
# The only SQLite-generated table allowed to exist: AUTOINCREMENT bookkeeping for
# incident_events. Autoindexes are type='index' in main.sqlite_master and never appear here.
SQLITE_INTERNAL_TABLE_ALLOWLIST = ("sqlite_sequence",)


@dataclass(frozen=True)
class ForeignKeyViolation:
    child_table: str
    child_columns: tuple[str, ...]
    parent_table: str
    parent_columns: tuple[str, ...]
    violating_rows: int


def application_tables(connection) -> tuple[str, ...]:
    """Enumerate exactly the application tables of the verified version-2 schema.

    Read-only; no PRAGMA dependency; main.sqlite_master only. Called after verify_schema has
    proven the exact version-2 schema inside the migration transaction, and independently
    re-asserts the pinned inventory instead of trusting a broad name filter:

      * rows with type='table' only (views, indexes, autoindexes and triggers never qualify);
      * names in SQLITE_INTERNAL_TABLE_ALLOWLIST are excluded by exact match, and any *other*
        sqlite_* name is an unexpected internal object -> fail closed;
      * the remaining set must equal APPLICATION_TABLE_INVENTORY exactly: one extra table, one
        missing table, or a renamed table raises StoreError.

    An unexpected table therefore can never be silently skipped, and sqlite_sequence can never
    be mistaken for an application table. Returns the inventory in canonical (pinned) order.
    """
    rows = connection.execute(
        "SELECT name FROM main.sqlite_master WHERE type = 'table'"
    ).fetchall()
    present = set()
    for (name,) in rows:
        if name in SQLITE_INTERNAL_TABLE_ALLOWLIST:
            continue
        if name.startswith("sqlite_"):
            raise StoreError(
                f"unexpected SQLite-internal table {name}; schema is not verifiable"
            )
        present.add(name)
    expected = set(APPLICATION_TABLE_INVENTORY)
    if present != expected:
        missing = tuple(sorted(expected - present))
        extra = tuple(sorted(present - expected))
        raise StoreError(
            f"application table inventory mismatch (missing={missing}, unexpected={extra})"
        )
    return APPLICATION_TABLE_INVENTORY


def _foreign_key_fallback_violations(connection) -> list:
    violations = []
    for child_table in application_tables(connection):          # every app table in main
        cursor = connection.execute(
            f"PRAGMA foreign_key_list({quote_identifier(child_table)})"
        )
        columns = _result_columns(cursor)
        if columns[:8] != FOREIGN_KEY_LIST_REQUIRED:
            raise StoreError(
                "foreign_key_list result shape is not the documented SQLite shape; "
                "foreign keys cannot be verified on this runtime"
            )
        groups = {}
        for row in cursor.fetchall():
            groups.setdefault(row[0], []).append(row)            # group by FK id
        for fk_id, group in groups.items():
            group.sort(key=lambda row: row[1])                   # by seq
            child_columns = tuple(row[3] for row in group)
            parent_table = group[0][2]
            declared_parent = tuple(row[4] for row in group)
            if any(name is None for name in declared_parent):
                # SQLite leaves "to" NULL when the FK targets the parent PRIMARY KEY.
                resolved = _parent_primary_key_columns(connection, parent_table)
                if resolved is None or len(resolved) != len(child_columns):
                    raise StoreError(
                        f"cannot resolve parent key for {child_table} -> {parent_table}; "
                        "foreign keys cannot be verified (unsupported capability)"
                    )
                parent_columns = resolved
            else:
                parent_columns = declared_parent
            if len(parent_columns) != len(child_columns):
                raise StoreError(
                    f"composite FK arity mismatch {child_table} -> {parent_table}"
                )
            count = _null_exempt_violation_count(
                connection, child_table, child_columns, parent_table, parent_columns
            )
            if count:
                violations.append(
                    ForeignKeyViolation(
                        child_table=child_table,
                        child_columns=child_columns,
                        parent_table=parent_table,
                        parent_columns=parent_columns,
                        violating_rows=count,
                    )
                )
    return violations                              # empty list == every FK proven clean
```

`application_tables` runs only against the post-DDL, post-`verify_schema` schema inside the migration transaction, and its set-equality assertion is deliberately redundant with `verify_schema`: any unexpected, missing, or renamed table becomes a fail-closed schema error instead of a silent skip, so the FK gate can never report "zero violations" over a partial inventory. Tables are enumerated from `main.sqlite_master` only, so this helper works on every supported runtime and adds no PRAGMA dependency.

The parent key for a `to IS NULL` FK is derived from `table_info(parent)` primary-key ordinals (`pk > 0`, ordered by that ordinal); no primary key, or an arity mismatch, is an unresolvable-capability error rather than a guess:

```python
def _parent_primary_key_columns(connection, parent_table) -> tuple[str, ...] | None:
    cursor = connection.execute(f"PRAGMA table_info({quote_identifier(parent_table)})")
    pk_columns = sorted((row[5], row[1]) for row in cursor.fetchall() if row[5] > 0)
    return tuple(name for _, name in pk_columns) or None
```

**Semantics that must be preserved exactly (MATCH SIMPLE).** SQLite treats a foreign key as satisfied when **any** child key column is `NULL`; only rows whose child key has **no `NULL` component** must have a matching parent row across **every** mapped column. The fallback therefore counts, per FK group:

```python
# child rows with a fully non-NULL key that have no matching parent row
def _null_exempt_violation_count(connection, child, child_cols, parent, parent_cols) -> int:
    c, p = quote_identifier(child), quote_identifier(parent)
    not_null = " AND ".join(f"c.{quote_identifier(col)} IS NOT NULL" for col in child_cols)
    match = " AND ".join(
        f"p.{quote_identifier(pcol)} IS c.{quote_identifier(ccol)}"
        for ccol, pcol in zip(child_cols, parent_cols)
    )
    sql = (
        f"SELECT COUNT(*) FROM {c} AS c "
        f"WHERE {not_null} AND NOT EXISTS "
        f"(SELECT 1 FROM {p} AS p WHERE {match})"
    )
    return connection.execute(sql).fetchone()[0]
```

Identifiers are taken only from **validated schema metadata** (`foreign_key_list` names and the parent's `table_info` primary-key order), never from request input, and are quoted with `quote_identifier()` (double quotes, interior double quotes doubled). A FK whose parent table, parent key, or arity cannot be resolved exactly aborts the migration with a bounded unsupported-capability error.

#### 7.6.4 JSON capability (unchanged) and `foreign_keys` enforcement

- The `SELECT json_valid('{}')` probe in §3.8 remains a **pre-DDL** gate and must fail closed when the function is unavailable. It is not replaced by a version comparison or a build-option guess.
- `PRAGMA foreign_keys == 1` verification remains **before** the write transaction (changing it inside a transaction is a no-op). FK *enforcement* is verified there; FK *data integrity* is verified by the §7.6.3 gate.

#### 7.6.5 Failure semantics and version policy

- **Unsupported cannot look successful**: an unsupported, ignored, or shape-mismatched PRAGMA is never interpreted as an empty or passing result. Every path that cannot positively prove a required property raises `StoreError` and the migration stops.
- **Before DDL where possible**: `select_foreign_key_validation_strategy` and the JSON probe run before the transaction opens, so a runtime that cannot support the required checks aborts before any DDL or data mutation. Compatibility checks that depend on the post-migration schema (index definitions, FK rows) run inside the transaction and therefore roll back completely.
- **Narrow limitation, not a new requirement**: if an exact safe fallback cannot be specified for a feature on a given runtime, that is documented as a **migration capability limitation** for that runtime and the migration stops safely. It is explicitly **not** a proposal to raise the project-wide minimum.
- **Owner decision boundary**: adopting a project-wide minimum SQLite
  runtime/version is a separate owner decision and remains **UNAPPROVED**
  (Choice 2). The accepted Python support floor in Section 7.6.6 / Choice 6
  is a distinct policy decision; it neither sets a SQLite minimum nor
  changes Section 7.6 capability detection, fallbacks, or fail-closed
  behavior.
- **Probe no-row rule (all probes)**: every scalar migration/verification probe — `PRAGMA foreign_keys`, `SELECT json_valid('{}')`, initial and post-migration `PRAGMA user_version`, and the §7.6.3 fallback `SELECT COUNT(*)` — must fail closed with a bounded `StoreError` on a missing/malformed row (see §3.8 probe-handling table): pre-DDL probes before any transaction/DDL; in-transaction probes raise and roll back. No probe may index a missing row or treat absence as success.

#### 7.6.6 Python runtime support — separate owner decision, Choice 6 recorded (NOT OD-1–OD-4)

**Status: owner Choice 6 recorded 2026-12-12 (authorization proposal §3) — the owner accepted `requires-python >=3.13` as the project-wide Python support-floor decision. That acceptance is a support-policy decision only: no runtime, source, CI, or container change is implemented or authorized by it. This subsection is not part of OD-1–OD-4.**

- **[Verified]** Python 3.10 reached end-of-life on **2026-10-01**; final release 3.10.22; no further security updates (<https://devguide.python.org/versions/>; <https://www.python.org/downloads/release/python-31022/>, accessed 2026-12-12). Python 3.11 is in security-only maintenance with end-of-life 2027-10; 3.13/3.14/3.15 have longer runways (same source).
- **[Verified]** Pinned baseline: `pyproject.toml:10` `requires-python = ">=3.10"`; CI selects **only** Python 3.10 (`ci.yml:35,80`) on floating runners; incident/anomaly/payment Dockerfiles use floating `python:3.11-slim` (incident `Dockerfile:1`), base service `python:3.10-slim`; no digest pinning. Tested runtime (CI 3.10) therefore differs from shipped runtime (container 3.11) — a misleading assurance gap.
- **[Verified]** The anomaly service carries an (unpinned) CPU PyTorch dependency (`services/anomaly_service/requirements.txt`, `torch --index-url …/whl/cpu`). PyTorch 2.15 (2026-10-28) supports Python **3.11 through 3.15** and drops 3.10 (<https://pytorch.org/blog/pytorch-2-15-release-blog/>, accessed 2026-12-12); the resolved torch version in this repo floats, so per-dependency compatibility must be re-verified for the chosen floor at implementation time.
- **[Recorded owner decision — accepted 2026-12-12]** The accepted support policy is (i) a project-wide Python support floor of `requires-python >=3.13` (supported, longer runway than 3.12); (ii) **project-wide coverage:** CI must test the selected minimum Python **and** the actual runtime of **each** service image — `incident_service`, `anomaly_service`, `payment_service`, `base_service` — including CI build coverage for every image (the pinned CI builds only base + incident-manager), not the incident-manager image alone; (iii) choose each image's container Python release only after verifying that service's direct runtime dependencies and supported platforms (including CPU PyTorch for anomaly) — evaluate current supported 3.14/3.15 releases on evidence rather than assuming the newest is compatible; a supported-version alternative to 3.13 may be offered only with dependency/lifecycle evidence; (iv) pin **each** service image's base image **by digest**, with a defined controlled security-update/re-pin cadence per image. (The Choice 2 in-image *SQLite* diagnostics remain incident-service-specific, as the only SQLite-backed service evidenced; Python coverage is project-wide.)
- Python 3.10 must not remain the default recommendation. Any exceptional temporary acceptance of an EOL interpreter would require a separately explicit, time-bounded owner risk record; it must not be inferred from silence, from this document, or from Choice 2.
- **Distinctness:** this Python decision is separate from the SQLite-minimum decision (§7.6.5, still UNAPPROVED). CPython 3.13's `sqlite3` build requirement (SQLite ≥3.15.2, <https://docs.python.org/3.13/library/sqlite3.html>, accessed 2026-12-12) is a CPython fact, not an ARES SQLite minimum. **The Python support-floor decision was recorded on 2026-12-12; its acceptance does not authorize implementation**; this task changes no `pyproject.toml`, CI, Dockerfile, or requirement.

---

## 8. Expanded Acceptance-Test Matrix (Future Specifications — NOT RUN)



These are future acceptance-test specifications only. **No product tests were run, no DDL was executed, and no database was opened or migrated in this documentation-only task.** Each test names the invariant, fixture/DB state, operation, expected persisted rows/state, and expected failure/result.



### Migration

1. Fresh empty v0 → v2 in one invocation.

2. Exact recognized unversioned 0.27 with representative rows → v2 without data loss.

3. Partial/unrecognized v0 fails without change.

4. v1 → v2; v2 validates/no-ops; future version fails closed.

5. Injected failure after each DDL step rolls back objects and restores exact previous `user_version` and schema.

6. Reinitialization is idempotent.

7. Concurrent initializers serialize under `BEGIN IMMEDIATE` and bounded busy timeout.

8. Foreign-key pragma enabled before transaction; the capability-probed FK gate (§7.6.3) runs before commit.

9. Schema verification failure occurs before commit and causes rollback.

10. Missing JSON function is detected before DDL.

11. Commit busy is bounded; active transaction rolled back; no false success.



### Snapshot

12. Envelope contains every `SourceSnapshotReference` field except self-hash.

13. Complete digests and format-version set included.

14. `hashes_computed_by="server"` included.

15. All three body hashes appear under the exact `body_sha256` mapping.

16. Body hashes use exact stored/retrieved TEXT `str` encoded UTF-8.

17. Changes to any body/hash/reference/format/legacy digest fail retrieval.

18. Legacy Phase 0.25–0.27 hash semantics unchanged.



### DDL and audit

19. Four `CREATE TABLE` statements statically reviewed for valid SQLite syntax; no DDL execution in this task.

20. SHA CHECKs reject uppercase, short, long, and non-hex inputs.

21. Nullability matches Pydantic contracts.

22. FKs, RESTRICT actions, child indexes, and triggers match design.

23. Proposal lifecycle columns absent; no polymorphic FK.

24. Idempotency link/tombstone semantics internally consistent (5.3).

25. Audit body round-trips into Pydantic `AuditEvent`, incl. null/non-null actor and incident.

26. `event_sha256` verifies through the actual model validator.

27. Every SQL projection equals body; mismatch rejects.

28. Append-only triggers reject UPDATE/DELETE.

29. `json_valid` requirement applies only when the capability probe passes; probe failure fails before DDL.

30. Hash/triggers are not misrepresented as protection from privileged DB rewrites.



### Idempotency

31. Same key+scope → same key hash; changed scope → changed key hash.

32. Key hash independent of payload hash.

33. Every `OperationIntent` semantic field changes payload hash when changed.

34. Same key/scope/payload replays original response.

35. Same key/scope/different payload conflicts (409-style) and never looks like success.

36. Concurrent same-request creates one proposal/snapshot/row.

37. Concurrent different-payload requests yield one winner and one conflict.

38. Fast and locked replay/conflict paths append the appropriate audit event transactionally.

39. Audit failure rolls back and never claims persistence.

40. Raw key never appears in persistence/log/audit/trace/error.

### Round 3 final consistency and integrity (FUTURE SPECIFICATION — NOT RUN)

**Historical replay integrity (R3-A)**

41. ACTIVE same-key/same-payload replay skips source reconstruction.

42. Replay returns only after validating the RequestIdempotencyRecord, proposal body/hash/projections, source snapshot row/body hashes/reference/envelope, and cross-record IDs.

43. Replay succeeds after the current incident changes, while persisted-record tampering fails closed.

44. Tampering each proposal SQL projection independently is rejected.

45. Tampering each source-body hash, source body, snapshot envelope member, or source reference is rejected.

46. Missing linked proposal/snapshot row is an integrity failure.

47. Fast lookup miss + concurrent insertion takes locked validated replay/conflict.

48. Fast lookup hit + missing locked re-read fails closed and never creates a new record.

**Trusted scope (R3-B)**

49. Actor mismatch rejected before hash computation and before any DB lookup/audit write.

50. Scope operation/resource cannot be supplied or overridden by an external caller.

51. Resolved server incident ID equals reconstructed bundle and persisted proposal/snapshot incident.

52. Raw key is absent from persisted columns, audit body/details, logs, traces, returns, and exceptions.

**Blocked creation and audit FKs (R3-C)**

53. Freshness mismatch rolls back all proposed snapshot/proposal/idempotency creation changes.

54. After confirmed rollback, a separate proposal_blocked event is inserted with only FK values whose parents exist.

55. No idempotency row means request-key FK projection is NULL; optional hash detail is non-secret and valid.

56. Missing incident (established by the in-transaction re-query, §7.6 note in 6.3) means incident FK projection is NULL; no dangling reference, and the attempted identifier appears only as the `requested_incident_id` detail.

57. Existing changed incident may be referenced by FK.

58. Event body and every SQL projection compare exactly.

59. Failure of the second audit transaction does not claim a blocked event or a successful blocked result.

60. Repeated blocked attempts produce at most one event per attempt; no global once-only semantics are claimed absent persistent idempotency state.

61. Rollback failure blocks the second transaction and discards the connection.

**Proposal canonicalization and result typing (R3-D)**

62. Canonical serialized proposal body round-trips byte-for-byte as stored text.

63. created_at projection matches format_canonical_timestamp() exactly.

64. Blocked result is part of the result union; sentinel is defined; Markdown pseudocode fences are balanced.

**Migration schema recognition (R3-E)**

65. Fresh database reaches version 2 in one migration invocation.

66. Existing valid unversioned Phase 0.27 database is recognized only if every source-grounded table/index/FK/constraint matches.

67. incident_events.status_after NOT NULL is required; a nullable variant is rejected.

68. Partial, extra, or ambiguous app/internal schema objects fail closed.

69. Wrong column order/type/nullability/default/PK/CHECK/UNIQUE/FK/index direction/trigger definitions fail closed.

70. All four Phase 0.28.2 additive tables, named indexes, and append-only triggers match exact DDL.

71. The selected FK-validation strategy reports zero violations; user_version equals 2 before commit.

72. integrity_check follows the explicit policy chosen in §7.4/§7.5 (not a migration gate).

**SQLite error/rollback behavior (R3-F)**

73. Python 3.10 missing error metadata follows generic branch.

74. Python 3.11+ primary and extended BUSY/LOCKED values are classified correctly.

75. SQLITE_LOCKED text does not claim another independent connection.

76. Failed COMMIT with active transaction is rolled back only after checking in_transaction.

77. Rollback failure retains primary and rollback exceptions internally and does not claim transaction rollback.

78. No DDL retry occurs inside a partially completed transaction.



### Round 3.1 adversarial closure (FUTURE SPECIFICATION — NOT RUN)

**SQLite runtime compatibility (R3.1-A)**

79. Every schema-catalog read uses `main.sqlite_master`; no code path issues a query against `main.sqlite_schema`.

80. `index_xinfo` is used only after its six-column result shape is positively detected; an ignored pragma (no cursor columns) is classified unsupported, and no path treats "no rows" as capability proof.

81. On an unsupported runtime, index verification falls back to the three-column `index_list` shape + `index_info` and recovers uniqueness, key columns, `DESC`/`ASC` direction, collation, explicit-index origin, and partial-index predicate from `index_list` plus the stored `CREATE INDEX` SQL.

82. A stored `CREATE INDEX` containing quoted identifiers or literals with whitespace/keywords is tokenized without rewriting; a differing direction, collation, or partial predicate is rejected.

83. Stored SQL and `index_info` disagreeing on key columns is rejected rather than one source being preferred.

84. `foreign_key_check` is used only after its four-column shape is detected; zero rows from an ignored pragma is not treated as success.

85. The fallback rejects a child row whose fully non-NULL key has no matching parent, for every FK in the baseline and Phase 0.28.2 schema, including a composite FK.

86. The fallback exempts rows where any child key column is NULL (MATCH SIMPLE); a composite FK with one NULL component is not counted as a violation.

87. A runtime exposing no provable FK-validation strategy aborts the migration before any DDL statement executes.

88. The `json_valid('{}')` probe still runs before DDL and fails closed when unavailable; it is not replaced by a version comparison.

89. `requires-python` and `pyproject.toml` are unchanged; no project-wide SQLite minimum is introduced or implied anywhere in the document.

**Replay scope binding (R3.1-B)**

90. A persisted row whose `scope` differs from `expected_scope` fails closed; it is neither replayed nor reported as a payload conflict.

91. Scope equality is semantic model equality after Pydantic validation of the stored scope, never a comparison of caller-supplied input.

92. Key digest, `expected_scope`, and `linked_resource_type` are all verified before the TOMBSTONE and payload classifications, on the locked re-read of the fast-hit path and on the concurrent-winner path.

93. `linked_resource_type != "proposal"` fails closed instead of replaying.

94. `response_reference` is returned exactly as persisted — not parsed as a proposal ID and not required to contain one.

95. `response_reference` is validated only by the `RequestIdempotencyRecord` `BoundedText` constraints plus the linked-resource type/ID binding to the validated proposal.

**Blocked-event FK parent race (R3.1-C)**

96. Deleting the incident between the confirmed creation rollback and the blocked transaction yields `incident_id = NULL` plus the `requested_incident_id` detail, and the audit insert still succeeds.

97. The FK parent is taken from the in-transaction re-query result, not from any creation-time existence fact; a changed-but-present incident is referenced by its canonical stored ID.

98. A missing trusted actor produces no blocked event and no blocked-success claim; no fallback actor is synthesized.

99. One sealed `AuditEvent` remains the sole source of every blocked-event projection; body and projections compare exactly.

100. No second transaction is attempted before rollback is confirmed; an uncertain outcome discards the connection and claims no blocked event.

101. The per-attempt blocked-event semantics remain documented: no global exactly-once emission is claimed.



### Round 3.2 consistency closure (FUTURE SPECIFICATION — NOT RUN)

**Idempotency column mapping (R3.2-A)**

102. A database created from exactly the Section 5.3 DDL executes the B0 existence query (`SELECT 1 FROM request_idempotency WHERE idempotency_key_sha256 = :k`) without a "no such column" error.

103. The locked `query_idempotency_record(...)` reads and returns the SQL `scope` column under that exact attribute name, and `RequestIdempotencyScope.model_validate_json(row.scope)` validates the scope written by the creation path.

104. A creation followed by a replay reads the exact scope text written by `insert_idempotency_record`; a static consistency check confirms no schema column, SQL query, projection, alias, or row attribute references `scope_json` anywhere (the Round 3.2 defect record is prose only).

105. A fast pre-check hit reads only row presence: no unlocked column value is used, and no source reconstruction occurs.

**Index inspection on both runtime shapes (R3.2-B)**

106. On a simulated pre-3.8.9 `index_list` result with exactly three columns (`seq`, `name`, `unique`), the fallback reads uniqueness, verifies key columns through `index_info`, and derives direction, collation, partial status, and explicit-index origin from the validated `main.sqlite_master` row and the bounded parser.

107. Missing, malformed, over-bound (64 KiB / 4 096 tokens), or `index_info`-disagreeing stored `CREATE INDEX` SQL makes the migration fail closed.

108. On the modern `index_xinfo` path, a uniqueness mismatch between `index_list`, the stored SQL, and the pinned inventory is detected and rejected.

109. An expected index name attached to a different table is rejected through `index_list(table_name)` membership and the `tbl_name` check.

110. Stored `CREATE INDEX` SQL that disagrees with `index_xinfo` on key columns, direction, or collation is rejected — the stored SQL is not used only to recover partial status.

111. Both branches return the identical `IndexDefinition` field set and values for the same persisted index; a field with no pinned comparator fails closed.

**Proposal scope binding (R3.2-C)**

112. A scope for incident A whose idempotency record links to a structurally valid proposal/snapshot chain for incident B fails closed.

113. No `request_idempotency_replay` event is committed for that mismatch, and the failure is not reported as a payload conflict.

114. A correctly bound proposal for incident A still replays after the incident's current version/status has since changed (historical replay semantics preserved).

**Helper and type contracts (R3.2-D)**

115. `application_tables` returns exactly the pinned eight-table inventory, excludes `sqlite_sequence`, and rejects an extra, missing, or renamed application table instead of silently skipping it.

116. Every `§7.6` helper/type identifier has an explicit contract (static check), and `parse_create_index_sql` fails closed on any input outside the declared bounded grammar.



### Round 3.3 integrity closure (FUTURE SPECIFICATION — NOT RUN)

**Idempotency payload binding (R3.3-A)**

117. **R3.3-A1 — mismatched persisted payload/proposal binding.** Setup: create a valid ACTIVE record and sealed proposal for intent A. Tamper: replace the persisted `request_idempotency.request_payload_sha256` with the valid `canonical_contract_sha256(..., record_type="request-payload")` value for a different intent B (the linked proposal body is left untouched and still contains intent A). Operation: retry with intent B under the same key and scope. Expected: persisted-integrity failure raised as the bounded `StoreError`; no `request_idempotency_replay`; no `request_idempotency_conflict`; no successful return of proposal A; transaction rolled back.
118. **R3.3-A2 — matching persisted record and proposal.** Setup: a valid ACTIVE record whose `request_payload_sha256` equals the recomputed hash of its linked proposal's intent, with an intact proposal/snapshot chain. Operation: retry with the identical intent. Expected: exactly one `request_idempotency_replay` event and `ProposalReplayResult` carrying the original `proposal_id` and the exact persisted `response_reference`.
119. **R3.3-A3 — ordinary different-payload retry.** Setup: an internally consistent ACTIVE record/proposal pair for intent A. Operation: retry with intent B under the same key and scope. Expected: `IdempotencyConflictResult` with the documented code/status, exactly one `request_idempotency_conflict` event, and no proposal ID in any success-shaped result.
120. **R3.3-A4 — proposal body tampering.** Setup: a valid record/proposal pair. Tamper: change a hashed intent field in the stored `proposal_body` without resealing `proposal_sha256`. Operation: replay. Expected: rejection before any replay event through the existing proposal-hash and unconditional canonical-body checks; the R3.3-A binding is not reached and is not bypassed.
121. **R3.3-A5 — no source reconstruction on a known-key replay.** Setup: a valid ACTIVE record with an intact persisted chain, and a mutable incident whose current version/status and current evidence have since changed. Operation: replay the identical intent. Expected: no reconstruction of current source data, no comparison against current incident state, and a successful replay.

**Persisted source-snapshot projections and legacy digests (R3.3-B)**

122. **R3.3-B1 — `evidence_body_sha256` tampered.** Setup: an intact snapshot row. Tamper: change only `source_snapshots.evidence_body_sha256`. Operation: replay. Expected: persisted-integrity failure before any replay event; no conflict event; no successful replay.
123. **R3.3-B2 — `investigation_body_sha256` tampered.** Setup: an intact snapshot row. Tamper: change only `investigation_body_sha256`. Operation: replay. Expected: identical fail-closed outcome as 122.
124. **R3.3-B3 — `remediation_plan_body_sha256` tampered.** Setup: an intact snapshot row. Tamper: change only `remediation_plan_body_sha256`. Operation: replay. Expected: identical fail-closed outcome as 122.
125. **R3.3-B4 — format-version projections altered independently.** Setup: an intact snapshot/proposal pair. Tamper: independently alter each of `evidence_format_version`, `investigation_format_version`, and `remediation_plan_format_version` in the stored row, then in the proposal reference. Operation: replay after each alteration. Expected: every alteration fails closed; no literal `1` substitution can mask a mismatched stored version.
126. **R3.3-B5 — legacy digest column altered.** Setup: an intact body and an intact reference. Tamper: change only one legacy digest column (`evidence_sha256`, `investigation_sha256`, or `remediation_plan_sha256`). Operation: replay. Expected: fail-closed persisted-integrity failure; the recomputed phase digest does not match the column.
127. **R3.3-B6 — self-consistent additive hash with inconsistent legacy digest.** Setup: a valid snapshot. Tamper: alter a body and also set its additive `*_body_sha256` to the hash of the new text, leaving the legacy digest column and the proposal reference unchanged. Operation: replay. Expected: the additive check passes but replay still fails closed through the original phase digest validator (body digest mismatch, and where applicable the body cross-link), proving the two checks are independent.
128. **R3.3-B7 — fully valid snapshot.** Setup: valid bodies, all three body-hash projections, all three format versions, all three legacy digests, the complete reference projection, and the aggregate envelope. Operation: replay. Expected: successful `ProposalReplayResult` with exactly one replay event.
129. **R3.3-B8 — exact TEXT hashing without serializer changes.** Setup: store bodies whose canonical JSON contains non-ASCII characters and no insignificant whitespace. Operation: replay. Expected: each additive body hash equals `hashlib.sha256(<exact retrieved str>.encode("utf-8")).hexdigest()`; the Phase 0.25/0.26/0.27 serializers and digests are unchanged, and no ARES-CANONICAL-JSON-V1 substitution occurs.

### Round 3.4 source-body identity binding (FUTURE SPECIFICATION — NOT RUN)

**These are architecture specifications only. They are NOT RUN in this documentation task.** Every negative scenario below assumes an attacker who can rewrite the stored bodies and then recompute every hash and digest link the design permits: the Phase 0.25 evidence digest, the Phase 0.26 investigation digest, the Phase 0.27 plan digest, both body cross-links, all three additive `*_body_sha256` columns, the persisted digest/version projections, the proposal reference fields it can rewrite, and the aggregate `source_snapshot_sha256`. Without that re-sealing the scenario merely reproduces R3.3-B and would not test R3.4-A. The persisted `source_snapshots.incident_id` and the proposal's incident identity stay bound to the original incident. **Round 3.5 exception (items 136-137 only)**: R3.4-A7 and R3.4-A8 are deliberately *not* ordinary replay scenarios and do not use that re-sealing assumption to claim a normal replay reaches stage D carrying an unsupported version. Each names its own validation boundary — a DDL insert attempt, a normal Pydantic validation, a pinned phase validator, or a direct `validate_source_body_bindings()` call on constructed values — and must be read at that boundary only. Items 130-135 and 138-139 keep the re-sealed/valid replay setups above unchanged.

130. **R3.4-A1 — evidence incident ID mismatch, fully re-sealed.** Setup: a valid snapshot, proposal, and ACTIVE idempotency record. Tamper: change `evidence.incident.incident_id` to a different incident; recompute `evidence_sha256` with the pinned Phase 0.25 helper, the investigation body's `evidence_sha256` and `investigation_sha256`, the plan body's `evidence_sha256`, `investigation_sha256`, and `remediation_plan_sha256`, all three `*_body_sha256` columns, every digest projection, and the aggregate envelope, so stages A, B, C, E, and F pass. Operation: replay the original intent. Expected: stage D rejects the evidence body's incident ID against `srow.incident_id`; bounded `StoreError`; no `request_idempotency_replay`; no `request_idempotency_conflict`; no success-shaped result; transaction rolled back; no source reconstruction and no current-incident lookup.

131. **R3.4-A2 — investigation incident ID mismatch, fully re-sealed.** Setup: a valid snapshot set. Tamper: change `InvestigationReport.incident_id` to a different incident; recompute its `investigation_sha256`, update the plan's `investigation_sha256`, recompute the plan digest, all enclosing additive hashes, and the aggregate. Operation: replay. Expected: stage D rejects the investigation body's `incident_id` against `srow.incident_id`; bounded `StoreError`; no replay event; no conflict event; no success-shaped result; rollback; no source reconstruction or current-incident lookup.

132. **R3.4-A3 — remediation-plan incident ID mismatch, fully re-sealed.** Setup: a valid snapshot set. Tamper: change `RemediationPlan.incident_id` to a different incident; recompute `remediation_plan_sha256`, its additive body hash, and the aggregate envelope. Operation: replay. Expected: stage D rejects the plan body's `incident_id` against `srow.incident_id`; bounded `StoreError`; no replay event; no conflict event; no success-shaped result; rollback; no source reconstruction or current-incident lookup.

133. **R3.4-A4 — evidence captured version mismatch, fully re-sealed.** Setup: a valid snapshot set. Tamper: change `evidence.incident.version` while leaving `srow.incident_version` unchanged; recompute the evidence digest, both downstream bodies' digest cross-links, the plan digest, the additive hashes, and the aggregate. Operation: replay. Expected: stage D rejects the captured version against `srow.incident_version`; the current `incidents.version` is never consulted; bounded `StoreError`; no replay event; no conflict event; no success-shaped result; rollback.

134. **R3.4-A5 — evidence captured status mismatch, fully re-sealed.** Setup: a valid snapshot set. Tamper: change `evidence.incident.status` while leaving `srow.incident_status` unchanged; recompute all dependent digests, additive hashes, and the aggregate. Operation: replay. Expected: stage D rejects the captured status by exact string equality against `srow.incident_status`; the current `incidents.status` is never consulted; bounded `StoreError`; no replay event; no conflict event; no success-shaped result; rollback.

135. **R3.4-A6 — evidence embedded format version mismatch, fully re-sealed.** Setup: a valid snapshot set with persisted `evidence_format_version = 1`. Tamper: set only `evidence.evidence_format_version = 2`, recompute the evidence digest and all enclosing hashes and projections so the body is self-consistent and A/B/C pass. Operation: replay. Expected: stage D rejects the evidence body's version against the persisted column/`EVIDENCE_FORMAT_VERSION`; bounded `StoreError`; no replay event; no conflict event; no success-shaped result; rollback.

136. **R3.4-A7 — unsupported format version, split by validation boundary (Round 3.5; A7a expanded per column by Round 3.6; none of the subcases claims a normal validated reference and a DDL-valid row both carry `2`).**
    - **R3.4-A7a — DDL isolation per format-version column (Round 3.6; three control/test pairs).** Setup for each pair: the exact Section 5.1 `source_snapshots` DDL in an isolated fixture (a fresh database per insert, or the control insert rolled back before the test insert, so the `snapshot_id` primary key cannot mask the result); a valid parent `incidents` row for the foreign key; and one complete, otherwise-valid insert value set — valid `incident_version`/`incident_status`, non-NULL bodies, all six digest/body-hash values (`evidence_sha256`, `investigation_sha256`, `remediation_plan_sha256`, `evidence_body_sha256`, `investigation_body_sha256`, `remediation_plan_body_sha256`) each in valid 64-character lowercase hexadecimal shape, a valid 64-character lowercase hexadecimal `source_snapshot_sha256` value (satisfying `length(source_snapshot_sha256) = 64 AND source_snapshot_sha256 NOT GLOB '*[^0-9a-f]*'`), valid `captured_at`, and `hashes_computed_by = 'server'` — with all three format-version columns `1`. Operation, per pair: (i) **control** — insert that value set unchanged; (ii) **test** — insert the identical value set with **only the tested column changed to `2`**, every other required value, parent row, and constraint unchanged — `source_snapshot_sha256` included, with the identical valid 64-character lowercase hexadecimal value used in the paired control insert. Expected, per pair: the control insert succeeds; the test insert is rejected by that column's `CHECK (... = 1)` constraint (CHECK failure is the only possible rejection cause, since nothing else differs); no unsupported row is stored. The three pairs are: **R3.4-A7a-1** — only `evidence_format_version = 2`; **R3.4-A7a-2** — only `investigation_format_version = 2`; **R3.4-A7a-3** — only `remediation_plan_format_version = 2`. These are schema-contract tests — not replay tests and not stage-D tests — and no schema change is requested or permitted by them.
    - **R3.4-A7b — normal Pydantic contract rejects an unsupported proposal-reference version.** Setup: normal `SourceSnapshotDigests` / `SourceSnapshotReference` validation (`execution_contracts.py:446-448`, all three version fields `Literal[1]`) with `evidence_format_version=2`. Expected: normal model validation raises `ValidationError` because the field is `Literal[1]`. This is a model-contract test; it does not reach persistence or replay, and no successfully validated reference carrying `2` is claimed to exist.
    - **R3.4-A7c — stage-D defensive check rejects an unsupported constructed row/body.** Setup: invoke `validate_source_body_bindings(srow, bodies)` directly, isolated from normal model parsing and SQL persistence (no replay, no stage-C phase validators, no database access). Construct the `PersistedSourceSnapshotRow` test value with an unsupported `evidence_format_version` (for example `2`) and a matching deliberately constructed body fixture (the evidence body's `evidence_format_version` likewise `2` and every other D-compared field made consistent with the constructed row) so the explicit pinned-constant comparison is the failing gate; build the deliberately malformed body copy with Pydantic v2 `model_construct()` only where needed to bypass validation locally — that bypass is confined to this test fixture, runs no production creation path, and is not a supported persistence/deserialization route. Expected: stage D raises the bounded `StoreError` because the evidence embedded version does not equal the pinned `EVIDENCE_FORMAT_VERSION` (`1`), even though the constructed row/body values agree with each other. This direct helper test proves the defense-in-depth validator only; it does not claim a DDL-valid row or a fully validated `SourceSnapshotReference` with version `2` exists, and the setup must not depend on constructing such values through `model_validate()` or inserting them through DDL.

137. **R3.4-A8 — investigation/plan version cross-binding, split by model-field type and validation boundary (Round 3.5; three independent subcases).**
    - **R3.4-A8a — investigation `int` fields parse, but the pinned phase validator rejects before D.** Setup: an otherwise-valid `InvestigationReport` with `investigation_format_version=2` (the field is `int`, `schemas.py:684`, as is `evidence_format_version` at line 686, so `2` passes that field's basic Pydantic type parsing). Operation: the pinned `_validate_investigation()` (`remediation_planning.py:129-140`), i.e. the stage-C phase validation — not stage D. Expected: `_validate_investigation()` rejects the unsupported value before stage D (likewise, `investigate()` rejects an unsupported evidence version before interpreting evidence, `investigation.py:841-844`); where the full replay adapter contract applies, that phase-validation failure is wrapped/mapped to the bounded `StoreError` exactly as Section 6.3 step 10 specifies for stage-C rejections. No normal replay is claimed to reach D in this subcase.
    - **R3.4-A8b — plan `Literal[1]` fields are rejected by normal Pydantic validation.** Setup: normal `RemediationPlan` validation (`schemas.py:727-731`, all three version fields `Literal[1]`) with `remediation_plan_format_version=2`, and separately a `Literal[1]` `evidence_format_version`/`investigation_format_version` field set to `2`. Expected: `ValidationError` before stage D. This is a schema/model-validation test, not a replay test, and no validated plan carrying `2` is claimed to exist.
    - **R3.4-A8c — stage-D defensive cross-binding on constructed models: five separate single-field direct-helper tests (Round 3.6).** Common setup for each of the five tests below (each test independent, from a fresh copy of the same baseline): invoke `validate_source_body_bindings(srow, bodies)` directly, isolated from stages A-C/E/F, normal parsing, phase validators, and SQL persistence. `srow` is the valid constructed `PersistedSourceSnapshotRow` with all three format-version columns `1`; `bodies` is a `ValidatedSourceBodies` built from the valid baseline evidence/investigation/plan bodies and the baseline recomputed digest strings, so every incident identity, captured version/status, non-altered embedded version, and digest cross-link (`bodies.evidence_sha256`/`investigation_sha256`/`remediation_plan_sha256` against the bodies' embedded digest fields) is valid and unchanged. In each test, **only the one named embedded field is altered to `2`** in a deliberately constructed copy of its body (Pydantic v2 `model_construct()` for the plan's `Literal[1]` fields, which normal validation forbids setting to `2`; the investigation copy is likewise constructed directly so stage C's `_validate_investigation()` is not run first) — no other field of any body, the row, or the digest strings is changed. The altered field therefore disagrees with both its persisted column (`1`) and its pinned supported constant (`1`), and that single-field embedded-version comparison is the failing gate. Expected in each test: stage D independently raises the bounded `StoreError`; no replay or conflict result is produced (a direct helper call, not a replay). `model_construct()` here bypasses validation solely to exercise a defensive internal helper; it is not a supported deserialization or persistence route, and no normally validated body carrying `2` is claimed. The helper stays pure: it reads only the passed row/body values, performs no database query, no current-incident lookup, no normalization, and no write. The five tests are:
      - **R3.4-A8c-1** — alter only `InvestigationReport.evidence_format_version` to `2`; assert `StoreError`.
      - **R3.4-A8c-2** — alter only `InvestigationReport.investigation_format_version` to `2`; assert `StoreError`.
      - **R3.4-A8c-3** — alter only `RemediationPlan.evidence_format_version` to `2`; assert `StoreError`.
      - **R3.4-A8c-4** — alter only `RemediationPlan.investigation_format_version` to `2`; assert `StoreError`.
      - **R3.4-A8c-5** — alter only `RemediationPlan.remediation_plan_format_version` to `2`; assert `StoreError`.

138. **R3.4-A9 — valid historical replay after live incident mutation.** Setup: a fully valid, correctly bound snapshot set (bodies, versions, cross-links, projections, reference, aggregate, proposal). After capture, mutate the live incident's current version/status and its current evidence. Operation: replay the identical intent. Expected: `ProposalReplayResult` with exactly one `request_idempotency_replay` event and the exact persisted `response_reference`; no freshness comparison against current incident state; no `incidents` query and no source reconstruction on the replay path. Positive scenario: this test asserts success, not a failure.

139. **R3.4-A10 — fully valid end-to-end snapshot binding.** Setup: a valid source row, evidence body, investigation body, plan body, all embedded identities and versions, both digest cross-links, the complete reference projection, the aggregate envelope, and the linked proposal/idempotency record. Operation: replay the identical intent. Expected: all stages A–F pass; exactly one `request_idempotency_replay` event; `ProposalReplayResult` carrying the original `proposal_id` and the exact persisted `response_reference`; no conflict event and no second snapshot/proposal.

**Coordinator SQLite error-handling coverage (M1)**

140. **FUTURE SPECIFICATION — NOT RUN — B0 SELECT failure.** Setup: a valid coordinator request whose preliminary B0 existence probe (`SELECT 1 FROM request_idempotency WHERE idempotency_key_sha256 = :k`) raises `sqlite3.OperationalError` (exercised with primary code 5, primary code 6, and a missing-metadata/other-primary variant). Operation: invoke the coordinator. Expected: the §6.3 OUTER handler (§7.4 classifier) raises the classified bounded `StoreError` — busy wording only for primary 5, locked wording only for primary 6, generic otherwise, never inferred from exception text; transaction state: B0 is an autocommit read, `connection.in_transaction` is false, and **no ROLLBACK is attempted**; mutation/audit guarantees: zero persisted mutation across `source_snapshots`, `operation_proposals`, `request_idempotency`, and `execution_audit_events` (no creation, replay, conflict, or blocked event), and no source reconstruction or later coordinator step runs; connection handling: the connection is closed by the surrounding `with` exit and never reused for this request. No result of any kind is returned.
141. **FUTURE SPECIFICATION — NOT RUN — Blocked-event INSERT failure.** Setup: a freshness rejection whose creation transaction has rolled back with rollback confirmed, after which the separate `proposal_blocked` transaction's audit INSERT (`append_audit`) raises `sqlite3.OperationalError`. Operation: invoke the coordinator with a stale-incident intent. Expected: the §6.3 OUTER handler (not a sibling of the creation `try`) raises the §7.4-classified bounded `StoreError` and `ProposalBlockedResult` is **not** returned; transaction state: the creation transaction remains rolled back and the blocked transaction is rolled back by the handler only if `connection.in_transaction` is still true; mutation/audit guarantees: no snapshot, proposal, or idempotency row is persisted from the creation attempt, and **no** `proposal_blocked` event is persisted or claimed (the failed INSERT leaves no committed audit row); connection handling: the connection is discarded (closed, never reused, no blocked-transaction retry on it).
142. **FUTURE SPECIFICATION — NOT RUN — Blocked-event COMMIT failure.** Setup: as in 141, except the blocked-event INSERT succeeds inside its transaction and the transaction's `COMMIT` (on `with self._write(...)` exit) raises `sqlite3.OperationalError` (e.g. busy at commit). Operation: invoke the coordinator with a stale-incident intent. Expected: `ProposalBlockedResult` is **not** returned and no blocked-event persistence is claimed; transaction state: the OUTER handler inspects `connection.in_transaction` after the failed COMMIT and rolls back **only if** still active — if the transaction is no longer active the handler still raises and never treats the uncertain commit as succeeded; mutation/audit guarantees: no creation rows are persisted, and the blocked event is not claimed as recorded (rolled back, or outcome uncertain and unclaimed — never reported as a committed blocked event); error outcome: the §7.4-classified bounded `StoreError` (primary 5/6/generic per metadata, with any rollback failure preserved alongside the primary in the exception chain); connection handling: discarded (closed, never reused). A later client retry is a new per-attempt invocation (item 60 semantics), not a continuation of this attempt.
143. **FUTURE SPECIFICATION — NOT RUN — Rollback failure while handling freshness rejection.** Setup: a creation transaction that raises the freshness sentinel (`_CreationFreshnessFailure`), where rollback then fails with `sqlite3.OperationalError` — exercised in both sub-forms: (a) `_write`'s own unguarded `ROLLBACK` raises and masks the sentinel, reaching the OUTER handler; and (b) `_rollback_confirmed(...)`'s rollback attempt raises, the helper retains the `OperationalError` in a separate variable before leaving its `except` block and returns `(False, rollback_failure)`, and the caller takes the discard path. Operation: invoke the coordinator with a stale-incident intent. Expected: the blocked-event transaction is **never attempted** — no blocked re-query, no `proposal_blocked` INSERT, no `ProposalBlockedResult`; transaction state: outcome uncertain (`connection.in_transaction` may remain true; rollback is never claimed confirmed); error outcome: bounded `StoreError` with the **primary failure and the rollback failure both preserved** in the exception chain for diagnosis (sub-form (a): §7.4-classified `StoreError` from the OUTER handler; sub-form (b): `StoreError` chained `from` the retained rollback `OperationalError` (`__cause__`), raised while still inside `except _CreationFreshnessFailure` so the freshness sentinel remains accessible as the implicit `__context__` — both failures preserved for diagnosis — blocked event expressly not written); mutation/audit guarantees: no creation result is claimed committed, no snapshot/proposal/idempotency success is reported, and no audit event (blocked, replay, or conflict) is claimed persisted for this attempt; connection handling: the connection is discarded (closed, never reused for any transaction).



Non-goals asserted by test design (future): no new proposal/approval/execute/run/cancel/recovery/reconciliation HTTP routes; no operation adapter, executable registry entry, or real-world mutation path (`REGISTERED_OPERATIONS` stays empty in the relevant phase).



---

## 9. Residual Risks and Explicit Non-Goals



### 9.1 Residual risks



1. **`user_version` vs. schema drift**: If the application code that reads the database assumes a certain schema shape but `user_version` is stale, reads may silently misbehave. The migration runner's schema validation step mitigates this, but cannot eliminate it entirely without a stricter versioning scheme.



2. **Concurrency anomalies under high load**: The `BEGIN IMMEDIATE` busy timeout (5 seconds) may cause `StoreError` under very high concurrent write load. The retry behavior is bounded; unbounded retries are not supported.



3. **Future tombstone/compaction (deferred)**: Phase 0.28.2 performs no GC and creates no tombstones (Section 5.3). Any future compaction that purges tombstones too aggressively could allow silent key reuse; its safe window is a deferred owner decision that must be documented and verified before implementation.



4. **Schema drift between `user_version` and actual code**: If a new code path reads the database without checking `user_version`, it may encounter unexpected schema. The acceptance tests (T9, T10) mitigate this but do not eliminate it.



5. **Source body format drift**: If the original Phase 0.25–0.27 serialization helpers are modified in a future phase, the stored bodies and their digests may become inconsistent. The format version fields (`evidence_format_version`, etc.) provide some protection, but the application must ensure backward compatibility. As of R3.3-B the replay path detects this class of drift: each stored body is re-validated with its pinned phase contract and re-digested with its original phase helper, and a changed helper produces a persisted-integrity failure instead of a silent replay. That detection is only as good as the pinned helpers being retained unchanged; three of the four reusable functions (`remediation_planning._validate_investigation`, `remediation_planning._sha256`, and the `_sha256`-style canonical encoding it shares with `investigation._investigation_sha256`) are private/internal today, so a future refactor could move them. Moving or renaming them is safe only while their byte-for-byte canonical encoding and hash exclusions are preserved; replacement by a different serializer is a Phase 0.25–0.27 semantic change and out of scope for Phase 0.28.2. R3.4-A does not change this risk: it adds identity binding, not serializer portability.



6. **Semantically re-sealed source bodies (R3.4-A scope)**: before Round 3.4, a stored body belonging to a different incident could pass every check if its author recomputed that body's digest, the downstream digest cross-links, the additive body hashes, the version projections, the proposal reference fields, and the aggregate envelope. Every hash was internally consistent, so the record replayed successfully even though the bodies no longer described the captured incident. R3.4-A closes that class on the replay path by binding every embedded incident ID, the evidence captured version/status, and every embedded format version to the persisted snapshot row and the pinned supported constants. Two limits remain and are not converted into a pass: the check is an integrity check over data the application already stores, so an actor able to rewrite the database and the pinned constants could still forge a consistent record; and it depends on the supported-version constants being extended deliberately if a future phase bumps a source format version, rather than coercing or silently accepting older bodies. Round 3.5 does not change this risk: it only splits the R3.4-A7/A8 future tests by validation boundary (DDL CHECK, normal `Literal[1]` Pydantic validation, pinned phase validators for the `int`-typed fields, and direct `validate_source_body_bindings()` calls on deliberately constructed fixtures), because a normally validated reference and a DDL-valid row cannot carry an unsupported version; the direct-helper subcases are defensive coverage for a constructed-value boundary, not a claim that such a record can be persisted or replayed.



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



**Implementation is NOT AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION.** **Choice 1 owner decision (2026-12-12): Option A selected; Option B not selected.** The Owner Decision Register (at the head of this document, before Section 1) now records the owner's explicit selections: all four decisions (OD-1 through OD-4) are **OWNER-APPROVED — RECORDED (Option A each)**. Recording those decisions does not authorize implementation: the implementation phase may begin only after a separate, explicit owner authorization for implementation — reconciled by Choice 1 option: **under Choice 1-A**, the still-unimplemented production producer, production `test_identity` rejection, and production expiry/trusted-clock enforcement are **deferred to the separate identity-enablement milestone and are not Phase 0.28.2 implementation prerequisites** (production privileged creation remains disabled until that milestone is separately designed and authorized); **under Choice 1-B**, Phase 4 remains blocked until the non-IdP trust mechanism is separately specified and reviewed, and only then do those items become prerequisites for the Phase 4 work. No implementation authorization has been granted by this document, its publication, or any prior commit. **Remediation clarification:** under Choice 1-A the deferred identity-enablement items (producer, production `test_identity` rejection, production expiry/trusted-clock enforcement) are a separate future milestone and are **not** Phase 0.28.2 acceptance obligations, while the §6.1 clock-injection/no-`assert` coordinator hardening **is** in-phase; under Choice 1-B the deferred items return only after the separately specified/reviewed non-IdP trust-mechanism design. Separately, the Python support-floor decision has been recorded under §7.6.6 / authorization-proposal Choice 6 (`requires-python >=3.13`). It satisfies the owner-decision prerequisite only; implementation and its runtime/CI/container changes remain subject to separate explicit owner authorization. It does not resolve or approve the distinct SQLite minimum, which
remains UNAPPROVED.

**Separate production gate:** The production deployment/migration gate is
distinct from this implementation gate. Choice 4 confirms the recovery
sequence only; retention, encryption/access control, RPO, and RTO remain
unresolved. These values and a successful scratch-copy restore/migration
rehearsal remain prerequisites to production migration, together with
separate production authorization. Choice 5 confirms the single-instance/
same-host posture but does not grant production-deployment permission.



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

- ✅ No audit CASCADE or SET NULL destroys/rewrites historical records (RESTRICT only)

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

- ✅ All four owner decisions are recorded as OWNER-APPROVED — RECORDED (Option A each); implementation remains NOT AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION

- ✅ Every material repository fact has an exact path/line/commit citation

- ✅ External references support only the claims attributed to them

- ✅ [Historical/superseded publication snapshot — true of the earliest review-branch commits only; the current review branch contains three governance artifacts relative to main: this addendum, the Owner Decision Brief, and the Implementation-Authorization Proposal] Only the existing architecture Markdown artifact is changed in the review branch commit

- ✅ Push is a normal fast-forward; no force push, new branch, PR, or main change

- ✅ SQLite schema catalog is read from `main.sqlite_master`; there is no unqualified reliance on `main.sqlite_schema` (R3.1-A)

- ✅ `PRAGMA index_xinfo` and `PRAGMA foreign_key_check` are positively feature-detected by result shape; `index_list`/`index_info` + stored `CREATE INDEX` SQL and `foreign_key_list` fallbacks are fully specified, and an unprovable capability fails closed before DDL (R3.1-A)

- ✅ No project-wide SQLite minimum is adopted or implied; the SQLite
  minimum remains **UNAPPROVED** under Choice 2. Separately, the Python
  support-floor decision (`requires-python >=3.13`) is accepted under
  Section 7.6.6 / Choice 6 as policy only; that acceptance does not
  authorize changes to `pyproject.toml`, CI, Dockerfiles, requirements,
  or runtime configuration.
- ✅ Every migration/verification `fetchone()[0]` probe (`foreign_keys`, `json_valid`, initial/post-migration `user_version`, fallback FK `COUNT(*)`) has a specified bounded-`StoreError` no-row behavior and transaction boundary (§3.8 probe table; §7.6.5); simulated-shape tests are not claimed as old-runtime execution
- ✅ Python runtime support is recorded as a **separate** owner decision (§7.6.6; not OD-1–OD-4): Python 3.10 EOL 2026-10-01 verified against primary sources; the owner accepted `requires-python >=3.13` (+ CI/container alignment + digest pinning) as the project-wide support-floor decision on 2026-12-12 (authorization-proposal Choice 6), but no runtime, source, CI, or container change is implemented or authorized by that acceptance; CPython 3.13's SQLite ≥3.15.2 build requirement is distinguished from any ARES SQLite minimum, which remains UNAPPROVED (Choice 2 deferred; none adopted)

- ✅ Replay validation receives `expected_scope` and binds key digest, exact expected scope, and linked resource type **before** replay/conflict classification, on both the fast-hit locked re-read and the concurrent-winner path (R3.1-B)

- ✅ `response_reference` stays `BoundedText`-only and is returned unchanged; no URI scheme, URL, or proposal-ID encoding is invented (R3.1-B)

- ✅ The blocked audit event derives `incident_id` from an in-transaction re-query inside the second `BEGIN IMMEDIATE`; the stale creation-time existence flag is gone (R3.1-C)

- ✅ Blocked-event attribution requires the trusted `ActorContext`; a missing actor means no event and no blocked-success claim (R3.1-C)

- ✅ Request-idempotency scope is stored and read only as the SQL column `scope`; B0 reads row existence only; no query, projection, or row attribute references `scope_json` (R3.2-A)

- ✅ Index inspection handles both the mandatory three-column `index_list` shape and `index_xinfo`, and both branches return the same complete `IndexDefinition` (owning table, ordered key columns, direction, collation, uniqueness, partial status, WHERE tokens) with stored SQL cross-checked against the PRAGMA result (R3.2-B)

- ✅ Replay binds the validated proposal's `incident_id` to `expected_scope.resource_scope` before any replay event or replay result; a valid chain for another incident fails closed with no replay event (R3.2-C)

- ✅ An ACTIVE idempotency record's `request_payload_sha256` is re-derived from the fully validated linked proposal's intent (`canonical_contract_sha256(proposal.intent, record_type="request-payload")`) and required to match before any replay or payload-conflict classification; a mismatch fails closed with no replay and no conflict event (R3.3-A)

- ✅ The `TOMBSTONE` classification is explicitly kept before ACTIVE-record validation, with the reason stated; tombstone behavior, retention, and FK rules are unchanged (R3.3-A)

- ✅ Replay reads all 19 `source_snapshots` columns by name in DDL order through `PersistedSourceSnapshotRow`/`query_source_snapshot`, including the three format-version and three body-hash columns previously omitted (R3.3-B)

- ✅ Each additive `*_body_sha256` is recomputed over the exact retrieved TEXT (UTF-8) and compared with its persisted column before any parse or reserialize (R3.3-B)

- ✅ All three stored format versions are read and compared with the proposal's `SourceSnapshotReference.digests`; literal `1` is not injected during replay reconstruction (R3.3-B)

- ✅ Each stored body is re-validated against its original Phase 0.25/0.26/0.27 contract and re-digested with that phase's pinned helper, then compared with both the persisted column and the proposal reference; private-helper reuse is stated explicitly (R3.3-B)

- ✅ Every `SourceSnapshotReference` field is compared with its stored row (E), and the aggregate envelope is recomputed last (F) only after A–E pass (R3.3-B)

- ✅ Every validated source body is bound to the persisted snapshot row's incident identity and captured metadata: all three embedded `incident_id`s, `evidence.incident.version`/`incident.status`, and every embedded format version (R3.4-A D)

- ✅ Each embedded format version is additionally checked against the pinned supported constant, so bodies, row, and reference that consistently declare an unsupported version still fail closed (R3.4-A) — with the Round 3.5 feasibility boundary stated: such a consistently-unsupported bundle cannot arise from a normally validated `Literal[1]` reference or a DDL-valid row, so it is specified only as a direct `validate_source_body_bindings()` defensive test on constructed values (R3.4-A7c/R3.4-A8c), while DDL rejection (R3.4-A7a), normal Pydantic rejection (R3.4-A7b/R3.4-A8b), and pinned phase-validator rejection for the `int`-typed investigation fields (R3.4-A8a) are specified at their own boundaries

- ✅ The semantic binding compares the persisted capture only — no current `incidents` query, no current-evidence read, and no source reconstruction on the historical replay path (R3.4-A)

- ✅ A hash remains an integrity checksum, not authentication: R3.4-A claims no provenance or authenticity proof (R3.4-A)

- ✅ A persisted-integrity failure appends neither `request_idempotency_replay` nor `request_idempotency_conflict` and is never downgraded to a conflict or replay (R3.3-A/R3.3-B/R3.4-A)

- ✅ R3.4-A7/A8 future tests are feasible at the boundary each names: A7a is a DDL `CHECK` rejection, A7b/A8b are normal `Literal[1]` Pydantic rejections, A8a is the pinned `_validate_investigation()` rejection of the `int`-typed investigation fields before D, and A7c/A8c invoke `validate_source_body_bindings()` directly on constructed values (`model_construct()` only where normal validation would reject, test-fixture-local and never a production/deserialization path); no subcase claims a normally validated reference or DDL-valid row carries version `2` (Round 3.5)

- ✅ R3.4-A9 (valid historical replay after live-incident mutation) and R3.4-A10 (fully valid end-to-end replay through A–F) remain unchanged positive-path specifications, and stage D / replay order / failure semantics are unchanged (Round 3.5)

- ✅ Stage D is specified per embedded investigation/plan version field: five separate direct-helper tests (R3.4-A8c-1 through R3.4-A8c-5) each alter only `InvestigationReport.evidence_format_version`, `InvestigationReport.investigation_format_version`, `RemediationPlan.evidence_format_version`, `RemediationPlan.investigation_format_version`, or `RemediationPlan.remediation_plan_format_version` respectively to `2` against an otherwise fully valid baseline, and each asserts `StoreError` from `validate_source_body_bindings()` (Round 3.6)

- ✅ DDL format-version enforcement is specified per column with isolation: for each of `evidence_format_version`, `investigation_format_version`, and `remediation_plan_format_version`, a valid version-1 control insert must succeed and an otherwise identical insert changing only that column to `2` must be rejected by its `CHECK (... = 1)` — all other required values, the parent `incidents` row, and constraints valid and identical (including an identical valid 64-character lowercase hexadecimal `source_snapshot_sha256` value in both inserts), with isolated fixtures so the primary key cannot mask the result (R3.4-A7a-1 through R3.4-A7a-3; Round 3.6, precision-fixed Round 3.7)

- ✅ Every §7.6 helper/type has an explicit contract, including `application_tables`, `parse_create_index_sql`, `quote_identifier`, `IndexDefinition`, `SchemaObject`, and `ForeignKeyViolation` (R3.2-D)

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

- [ ] All four owner decisions are recorded as OWNER-APPROVED — RECORDED (Option A each); implementation remains NOT AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION.

- [ ] Every material repository fact has an exact path/line/commit citation.

- [ ] External references support only the claims attributed to them.

- [ ] Only the existing architecture Markdown artifact is changed in the review branch commit.

- [ ] Push is a normal fast-forward; no force push, new branch, PR, or main change.

- [ ] SQLite schema catalog is read from `main.sqlite_master`; no unqualified reliance on `main.sqlite_schema`.

- [ ] `PRAGMA index_xinfo` and `PRAGMA foreign_key_check` are positively feature-detected by result shape; fallbacks are specified; an unprovable capability fails closed before DDL.

- [ ] `requires-python` is unchanged and no project-wide SQLite minimum is adopted or implied.

- [ ] Replay validation receives `expected_scope` and checks key digest, expected scope, and linked resource type before replay/conflict classification, on both routes.

- [ ] `response_reference` remains `BoundedText`-only and is returned unchanged; no invented URI/ID encoding.

- [ ] Blocked audit `incident_id` comes from an in-transaction re-query, not from a creation-time existence fact.

- [ ] Blocked-event attribution requires the trusted `ActorContext`; missing actor yields no event and no success claim.

- [ ] Idempotency scope uses only the SQL column `scope`; B0 reads row existence only; no `scope_json` reference remains.

- [ ] Both index branches validate `index_list`'s three mandatory columns (optional `origin`/`partial` by name), prove owning-table identity, and populate/verify uniqueness plus the full `IndexDefinition` against stored SQL and the pinned inventory.

- [ ] Replay requires `proposal.incident_id == expected_scope.resource_scope` before appending a replay event.

- [ ] Replay requires `record.request_payload_sha256 == canonical_contract_sha256(validated_proposal.intent, record_type="request-payload")` before any replay event, replay result, or payload-conflict classification (R3.3-A).

- [ ] Tombstone classification stays before ACTIVE-record validation, with its rationale documented and retention/FK behavior unchanged (R3.3-A).

- [ ] The replay source query selects all 19 `source_snapshots` columns by name in DDL order through a named projection type; no column is omitted and no positional index is used (R3.3-B).

- [ ] All three additive body hashes are compared with their persisted columns over the exact retrieved TEXT (R3.3-B A); all three format versions are read and compared with the proposal reference (R3.3-B B); all three legacy digests are recomputed with their pinned phase semantics and compared with both the columns and the reference (R3.3-B C); every reference field is compared with its row (R3.3-B E); the aggregate envelope is computed last (R3.3-B F).

- [ ] The validated bodies are bound to the persisted row before the reference comparison: every embedded `incident_id`, `evidence.incident.version` and `incident.status` against the captured row values, every embedded format version against its persisted column and the pinned supported constant, and the investigation/plan digest cross-links (R3.4-A D).

- [ ] No historical replay path queries the mutable `incidents` row or reconstructs current source state to satisfy the semantic binding (R3.4-A).

- [ ] R3.4-A7 is split by boundary — A7a DDL `CHECK` rejection (schema-contract, not replay/D), A7b normal `SourceSnapshotDigests`/`SourceSnapshotReference` `Literal[1]` rejection (model-contract), A7c direct `validate_source_body_bindings()` rejection on a constructed row/body — and no subcase claims a normally validated reference and a DDL-valid row both carry version `2` (Round 3.5).

- [ ] R3.4-A8 distinguishes the `int`-typed `InvestigationReport` fields (parse succeeds; pinned `_validate_investigation()` rejects before D — A8a) from the `Literal[1]` `RemediationPlan` fields (normal validation rejects before D — A8b), with direct stage-D cross-binding tested only on constructed models (A8c) (Round 3.5).

- [ ] Any `model_construct()` use is confined to a direct defensive-validator test fixture, is never described as a supported persistence/deserialization/production creation path, and `validate_source_body_bindings()` remains pure (passed values only; no database query, current-incident lookup, normalization, or write) (Round 3.5).

- [ ] R3.4-A9 and R3.4-A10 remain valid positive-path specifications (historical replay vs captured row metadata; fully valid end-to-end A–F), and stage-D design, replay algorithm, and failure semantics are unchanged (Round 3.5).

- [ ] Five separate direct-helper tests (R3.4-A8c-1 through R3.4-A8c-5) each alter only one of `InvestigationReport.evidence_format_version`, `InvestigationReport.investigation_format_version`, `RemediationPlan.evidence_format_version`, `RemediationPlan.investigation_format_version`, or `RemediationPlan.remediation_plan_format_version` to `2`, keep every other binding (row versions `1`, identities, captured metadata, other embedded versions, digest cross-links) valid and unchanged, and assert `StoreError` from `validate_source_body_bindings(srow, bodies)` (Round 3.6).

- [ ] For each `source_snapshots` format-version column, a valid version-1 control insert succeeds and an otherwise identical insert changing only that column to `2` is rejected by its `CHECK (... = 1)`, with all other required values, the parent row, and constraints valid/identical — including the identical valid 64-character lowercase hexadecimal `source_snapshot_sha256` value in both inserts — and isolated fixtures preventing primary-key masking (R3.4-A7a-1 through R3.4-A7a-3; Round 3.6, precision-fixed Round 3.7).

- [ ] A persisted-integrity failure produces no replay event and no conflict event and is never returned as a conflict result (R3.3-A/R3.3-B).

- [ ] Every §7.6 helper/type identifier has an explicit contract or exact existing reference; `application_tables` is pinned to the expected inventory.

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

| `git rev-parse HEAD` (original workspace) | `aadb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD` in `/c/Users/deysa/ares-platform-governance` |

| `git rev-parse main` (original workspace) | `418b8c3783dba79c09b8ac7ceda850ad48743c93` (stale local ref; live remote main is `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`) | `git rev-parse origin/main` in workspace — stale local ref, not current remote main |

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

  - A CHECK that evaluates to NULL is not a violation; CHECK is not a substitute for model validation on read.



- **SQLite FK support**: <https://www.sqlite.org/foreignkeys.html>

  - FK enforcement must be enabled per connection; child-key indexes are generally beneficial; `RESTRICT` blocks parent deletion/update while dependent rows exist.



- **SQLite JSON**: <https://www.sqlite.org/json1.html>

  - JSON functions are default from SQLite 3.38.0 but may be omitted with `SQLITE_OMIT_JSON`; `json_valid()` checks well-formed JSON.



- **SQLite runtime compatibility references (Round 3.1)** — these establish compatibility facts only; they do **not** approve a project-wide SQLite version policy or any owner decision:

  - Python 3.10 `sqlite3` documentation, SQLite **3.7.15** minimum: <https://docs.python.org/3.10/library/sqlite3.html>

  - SQLite **3.7.16** release notes, `PRAGMA foreign_key_check` added: <https://www.sqlite.org/releaselog/3_7_16.html>

  - SQLite **3.8.9** release notes, `PRAGMA index_xinfo` added: <https://www.sqlite.org/releaselog/3_8_9.html>

  - SQLite PRAGMA documentation — unknown PRAGMAs are silently ignored; inspect the result shape; `index_info`, `index_list`, and `index_xinfo` definitions: <https://www.sqlite.org/pragma.html>

  - SQLite schema-table documentation, legacy aliases including `sqlite_master`: <https://www.sqlite.org/schematab.html>

- **SQLite index-introspection compatibility references (Round 3.2)** — these establish SQLite/Python capability facts only; they do **not** approve a project-wide SQLite version policy, an index definition, or any owner decision:

  - SQLite release history: `PRAGMA index_xinfo` was added in **3.8.9**: <https://www.sqlite.org/changes.html>

  - SQLite source change that adds `index_xinfo` and the `origin`/`partial` columns of `index_list` together: <https://repo.or.cz/sqlite/sqlite-manifest.git/commit/2743846cdba572f616f56d310633703b8b50959e>

  - Django 5.2.18 SQLite introspection, documenting the three-column `index_list` shape on older SQLite and the five-column shape from 3.8.9 onward: <https://fossies.org/linux/www/django-5.2.18.tar.gz/django-5.2.18/django/db/backends/sqlite3/introspection.py>

  - Python 3.10 `sqlite3` documentation, SQLite **3.7.15** minimum (same reference as above): <https://docs.python.org/3.10/library/sqlite3.html>

- **Pinned Phase 0.25–0.27 identity, captured-metadata, and version anchors used by R3.4-A** — all verified at pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`; they establish model facts only and approve no design change:

  - `services/incident_service/schemas.py` (blob `107e68fd81d30bdab2ad21a24d678b14dfc9257f`) — `IncidentStatus = Literal["OPEN", "INVESTIGATING", "ESCALATED", "RESOLVED"]` at line 34; `EVIDENCE_FORMAT_VERSION = 1` at line 53; `EvidenceIncident` (lines 379–394) with `status: IncidentStatus` at line 389 and `version: int` at line 394; `IncidentEvidenceBody` (lines 538–548) with `evidence_format_version: int` at line 541; `IncidentEvidenceSnapshot` (lines 551–558); `INVESTIGATION_FORMAT_VERSION = 1` at line 565; `InvestigationReport` (lines 675–693) with `investigation_format_version: int` at 684, `evidence_format_version: int` at 686, and `investigation_sha256: str | None = None` at 693; `REMEDIATION_PLAN_FORMAT_VERSION = 1` at line 699; `RemediationPlan` (lines 724–752) with `remediation_plan_format_version: Literal[1]` at 727, `evidence_format_version: Literal[1]` at 729, and `investigation_format_version: Literal[1]` at 731. (The earlier `RemediationPlan` citation of 734–752 is corrected to the verified class range 724–752; `_validate_investigation` is verified at 129–164.)

  - `services/incident_service/main.py` (blob `d32bfd97e568500b3731039f185adcf9faee6f4f`) — `canonical_evidence_json(body)` at 718 (strips `evidence_sha256`, then sorted compact UTF-8 JSON with `ensure_ascii=False`), `evidence_sha256(body)` at 730, and the creation call at 1014. `services/incident_service/investigation.py` (blob `833390d697f381bca171674e031ec889d1c3c834`) — `investigate(snapshot)` at 820 rejects an unsupported evidence version before interpretation, builds `report_body` with `incident_id=snapshot.incident.incident_id` at 938–948, and computes `investigation_hash` at 951. `services/incident_service/remediation_planning.py` (blob `9361bf09e2eba912612093f195d682e8e19336a5`) — `_validate_investigation` at 129–164, `plan_remediation` at 256, plan `body` at 387–402 copying the report's `incident_id` and version/digest fields, `plan_hash = _sha256(body)` at 403.

- **Round 3.5 format-version validation-layer anchors** — all verified at pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`; they establish which layer rejects an unsupported version and approve no design change: `SourceSnapshotDigests` types all three format versions `Literal[1]` (`execution_contracts.py:446-448`) inside `SourceSnapshotReference` (lines 454-470), so normal validation rejects `2`; the Section 5.1 `source_snapshots` DDL carries `CHECK (... = 1)` on all three version columns, so a DDL-valid insert cannot store `2`; `IncidentEvidenceBody.evidence_format_version` is `int` (`schemas.py:541`) and `InvestigationReport`'s version fields are `int` (`schemas.py:684-686`), so `2` passes basic type parsing but is rejected by `investigate()` (`investigation.py:841-844`) / `_validate_investigation()` (`remediation_planning.py:130-140`) before stage D; `RemediationPlan`'s three version fields are `Literal[1]` (`schemas.py:727-731`), so normal validation rejects `2`. Direct `validate_source_body_bindings()` tests (R3.4-A7c/R3.4-A8c) may use Pydantic v2 `model_construct()` only for a field normal validation would reject, as a test-fixture-local bypass — never as a production, persistence, or deserialization path.

- **Pinned Phase 0.25–0.27 digest helpers used by R3.3-B** — all quoted at pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`; these establish helper semantics only and approve no design change:

  - `services/incident_service/main.py` (blob `d32bfd97e568500b3731039f185adcf9faee6f4f`) — `EVIDENCE_HASH_ALGORITHM`, `EVIDENCE_CANONICAL_SERIALIZATION`, `canonical_evidence_json(body)` (strips the `evidence_sha256` key, then `json.dumps(sort_keys=True, separators=(",", ":"), ensure_ascii=False)`) and the public `evidence_sha256(body)` at line 730; creation call `evidence_sha256(body.model_dump(mode="json"))` at line 1014.

  - `services/incident_service/investigation.py` (blob `833390d697f381bca171674e031ec889d1c3c834`) — `_canonical_json(obj)` and `_investigation_sha256(report_body)` at lines 48–59, called at line 951 on the report body built at lines 938–946.

  - `services/incident_service/remediation_planning.py` (blob `9361bf09e2eba912612093f195d682e8e19336a5`) — `_canonical_json(obj)` and `_sha256(obj)` at lines 95–101; the private validator `_validate_investigation(report)` at lines 126–166 (format versions, required/format-valid digests, summary/report gap agreement, and `_sha256(report.model_dump(mode="json", exclude={"investigation_sha256"})) == report.investigation_sha256`); plan creation `plan_hash = _sha256(body)` at line 403 with the body dict at lines 387–402, which `model_dump(mode="json", exclude={"remediation_plan_sha256"})` reproduces.

  - `services/incident_service/schemas.py` (blob `107e68fd81d30bdab2ad21a24d678b14dfc9257f`) — `IncidentEvidenceBody`/`IncidentEvidenceSnapshot` (lines 551–558), `InvestigationReport` (lines 675–693), `RemediationPlan` (lines 734–752), and the format-version constants at lines 53, 565, and 699.

  - `services/incident_service/execution_contracts.py` (blob `5af7532a03d844d9e943aea0920a00141c4010d7`) — `SourceSnapshotDigests` (lines 439–451), `SourceSnapshotReference` (lines 454–470), `OperationIntent` (lines 674–733), `OperationProposal` (lines 748–771), `request_idempotency_key_sha256` (lines 1862–1880). `services/incident_service/execution_canonical.py` (blob `791d256df065b836345d26e612d034dc3a6492f1`) — `canonical_contract_sha256(model, *, record_type, exclude=())` at lines 192–209.



- **AWS Builders' Library**, "Making retries safe with idempotent APIs": <https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/>

  - Same caller/request identifier plus same intent should return a semantically equivalent result.

  - Same identifier plus different parameters is a validation conflict.

  - The idempotency record and protected resource mutations must be atomic.

  - AWS is design guidance, not authority over ARES; ARES follows the stricter no-GC-while-resource-exists rule from its own architecture.



- **ARES-CANONICAL-JSON-V1** documentation and rules: `services/incident_service/execution_canonical.py`

  - NFC normalization of strings and object keys, lexicographic key sorting, compact JSON with `separators=(",", ":")`, no insignificant whitespace.

  - Domain separation: `f"ARES-CANONICAL-JSON-V1\n{record_type}\n{contract_version}\n"` prepended before SHA-256 (implemented inside `canonical_sha256()`; do not hand-build it). Verified signatures: `canonical_sha256(value, *, record_type, contract_version)`, `canonical_contract_sha256(model, *, record_type, exclude=())`.



- **Phase 0.28.1 contracts and state invariants**: `docs/phase-0.28.1-contracts-and-state-invariants.md`

  - Contains the contract vocabulary, event types, and contract shapes that 0.28.2 builds upon.



- **ARES Phase 0.28.1 architecture review**: completed review; report contains baseline inaccuracies to be corrected.



*Direct source facts are distinguished from design recommendations. Unresolved ambiguities are identified rather than papered over.*