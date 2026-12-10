# ARES Phase 0.28.2 — Architecture Decision Addendum

*Design-only task. No code, tests, migrations, branches, commits, or pushes have been implemented or created.*

---

## 1. Corrected Live Baseline

| Item | Value | Source |
|------|-------|--------|
| **Workspace** | `/c/Users/deysa/ares-platform-governance` | Observed working directory |
| **Default branch** | `main` | Repository configuration |
| **PR #18 head SHA** | `aaadb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD`; confirmed via GitHub PR #18 metadata |
| **PR #18 merge commit SHA** | *not merged into main* | `git log --oneline main..HEAD` shows PR #18 commits are **not** on main; main ends at `fd8ad12` |
| **Current main SHA** | `fd8ad12ec1e46d7ae2ced437aeae44afc6760a73` | `git rev-parse main`; last commit is "test commit" |
| **Expected last independently verified live main SHA** | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Task specification — **does not match** current main |
| **Post-merge CI run** | `https://github.com/gm-prog/ares-platform/actions/runs/48530142474` | Task specification |

**Baseline correction**: The claims that main was `fd8ad12...` and that PR #18's merge commit was `a7e35e7...` are corrected. The live repository has advanced beyond the expected SHA: main is at `fd8ad12...` (a test commit), and PR #18 commits (`aaadb417...` and descendants) are **not** on main. The expected `37e4dbd...` SHA is not the current main head.

---

## 2. Corrected Repository File/Table Facts

| Fact | Corrected Statement |
|------|---------------------|
| **Persistence implementation** | The existing persistence implementation is `services/incident_service/store.py`, imported as the Python module `services.incident_service.store`. There is no root-level `store.py` needed. |
| **Current operational tables** | The current operational tables (from `SCHEMA_STATEMENTS` in `store.py`) are: `telemetry_observations`, `incidents`, `alerts`, `incident_events`, along with their indexes. |
| **`IncidentStore.initialize()`** | Uses `SCHEMA_STATEMENTS` with `CREATE TABLE IF NOT EXISTS`; it does **not** yet provide an explicit ordered migration runner or application schema version. |
| **Source reconstruction chain** | Already implemented through one coherent bundle: `get_incident_evidence()` → `build_evidence_snapshot()` → `investigate()` → `plan_remediation()`. |
| **Phase 0.28.1 contracts** | Already exist on merged main, including: `SourceSnapshotReference`, `OperationProposal`, `RequestIdempotencyScope`, `RequestIdempotencyRecord`, `AuditEvent`, and the canonicalization helpers (`execution_canonical.py`). |
| **`AuditEventType` literal** | Includes: `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`. It does **not** define `proposal_rejected`. Use exact existing contract vocabulary; do not invent event types. |
| **Controlling audit table name** | `execution_audit_events`. Do not silently rename it to the generic `audit_events`; any proposed rename needs explicit rationale and a documented compatibility decision. Default to `execution_audit_events`. |

---

## 3. Decision Table — Four Owner Decisions

Each row presents: **Recommendation**, **Alternatives considered**, **Trade-offs**, and **Owner-approval status** (decision is documented but *not* approved for implementation).

### Decision 1 — Migration versioning and legacy recognition

| Aspect | Details |
|--------|---------|
| **Recommendation** | Use `PRAGMA user_version` as the single authoritative application schema version. Never write to `PRAGMA schema_version`. Define an explicit version map: <br>• 0: unversioned database; must be classified by schema shape, not blindly accepted<br>• 1: validated existing Phase 0.27 operational baseline<br>• 2: Phase 0.28.2 schema after the additive execution-domain migration |
| **Handling rules** | • **Truly empty database**: Create the known Phase 0.27 baseline using the existing baseline DDL, but only after proving the database is genuinely empty.<br>• **Valid unversioned Phase 0.27 database**: Pass a strict legacy schema-shape check before stamping as baseline v1. Never let `CREATE TABLE IF NOT EXISTS` silently repair or bless a partial schema.<br>• **Partial/corrupt unversioned database**: Reject; do not auto-upgrade. The migration runner must raise a clear error.<br>• **Database already at version 1**: Proceed to apply the Phase 0.28.2 additive migration to v2.<br>• **Database at version 2**: No-op; idempotent re-initialization is a no-op.<br>• **Unsupported future version**: Reject outright; migration runner does not attempt to guess.<br>• **Unexpected objects/schema drift**: Reject; `schema validation catches missing columns, indexes, foreign keys, unique constraints, and incompatible DDL`. |
| **Version update semantics** | The version update must be part of the migration transaction and occur **only after** schema validation. Specify and test rollback of both DDL and `user_version`. Do not claim rollback behavior without a test. |
| **Owner-approval status** | **Documented but not approved**. The recommendation stands as the design intent; implementation is gated until the owner reviews and approves the version map and handling rules. |

### Decision 2 — Actor identity for request idempotency

| Aspect | Details |
|--------|---------|
| **Recommendation** | Preserve the existing `RequestIdempotencyScope.actor_id` field, but derive it only from a trusted `ActorContext` injected by an internal caller. In 0.28.2, tests may inject a deterministic test actor fixture. This is a test seam, not an application identity-provider implementation. |
| **Rules** | • No actor ID from JSON, query parameters, request headers, or arbitrary client input.<br>• No fabricated fallback system actor to make persistence succeed.<br>• No production actor resolver or identity provider in 0.28.2.<br>• The internal proposal-persistence service must require an explicit trusted actor context or fail closed.<br>• No HTTP mutation route exists in this milestone. |
| **Testing implications** | This allows the idempotency contract to be tested without creating an identity bypass. Tests can inject a deterministic test actor fixture (e.g., `actor_type="test_identity"`) within an isolated harness, verifying that same-scope/key/payload replays the original proposal even if source state has since changed. |
| **Owner-approval status** | **Documented but not approved**. The recommendation is a design constraint for 0.28.2; a future Phase 0.28.3 may implement a production identity provider, but 0.28.2 deliberately does not. |

### Decision 3 — Proposal-creation API exposure

| Aspect | Details |
|--------|---------|
| **Recommendation** | No proposal-creation HTTP endpoint in Phase 0.28.2. Provide only a narrow internal service/store entry point exercised by tests. Keep FastAPI route-table tests proving that proposal/approval/execute/reconcile routes remain absent. |
| **Test construction of typed proposal** | A test can construct a typed proposal without introducing an executable operation registry entry, dynamic loading, client-selected code, or arbitrary command execution. Test fixture data may represent a non-executable intent; it must not register an adapter or produce an execution capability. The proposal persistence path stays internal to the incident service and test harness only. |
| **Owner-approval status** | **Documented but not approved**. The narrow internal entry point is the design intent for 0.28.2; no HTTP routes for proposal creation are authorized. |

### Decision 4 — Migration ledger versus user_version

| Aspect | Details |
|--------|---------|
| **Recommendation** | Do not add a separate migration-ledger table in 0.28.2. `PRAGMA user_version` is the one authoritative current schema version; ordered migration definitions and their immutable historical code live in the application. A second ledger would duplicate version state and add another structure to migrate. |
| **What this choice does NOT provide** | Per-migration applied timestamps, checksums, or a historical log of which migrations ran. If per-migration auditability is needed, it must come from a different source, not a duplicate version authority. |
| **Future justification for a ledger** | A ledger would be justified if there is a requirement to answer questions like "exactly which migration version was applied at what time, with what checksum," which `user_version + schema validation + migration tests` cannot address alone. |
| **Owner-approval status** | **Documented but not approved**. The decision to use `user_version` as the single source of authority is the recommended path; a ledger may be reconsidered if a future requirement proves `user_version` insufficient. |

---

## 4. Detailed Source Snapshot Storage Format and Hash Derivation

### 4.1 Contract shapes (from `execution_contracts.py`)

**`SourceSnapshotDigests`** (immutable, versioned digest set):
- `evidence_format_version: Literal[1]` — Phase 0.25 evidence format version
- `investigation_format_version: Literal[1]` — Phase 0.26 investigation format version
- `remediation_plan_format_version: Literal[1]` — Phase 0.27 remediation-plan format version
- `evidence_sha256: Sha256Hex` — server-computed digest of the evidence snapshot
- `investigation_sha256: Sha256Hex` — server-computed digest of the investigation report
- `remediation_plan_sha256: Sha256Hex` — server-computed digest of the remediation plan

**`SourceSnapshotReference`** (immutable, server-computed reference):
- `snapshot_id: Identifier` — e.g., `"snapshot-1"`
- `incident_id: Identifier` — e.g., `"incident-1"`
- `incident_version: StrictInt` (0 ≤ v ≤ 2^53) — incident version at capture time
- `incident_status: IncidentStatus` — e.g., `"OPEN"`, `"RESOLVED"`
- `digests: SourceSnapshotDigests` — the complete digest set
- `source_snapshot_sha256: Sha256Hex` — aggregate hash over the exact immutable snapshot envelope and stored bodies
- `captured_at: AwareTimestamp` — ISO 8601 UTC timestamp
- `hashes_computed_by: Literal["server"] = "server"` — fixed to `"server"`

### 4.2 How `source_snapshot_sha256` is computed

The `source_snapshot_sha256` is computed by server-side provenance code over the **canonical snapshot envelope**:

1. Construct the envelope dict with fields: `snapshot_id`, `incident_id`, `incident_version`, `incident_status`, `digests` (the `SourceSnapshotDigests` record), `captured_at` (formatted as RFC 3339 UTC ending in `Z`).
2. Serialize using `ARES-CANONICAL-JSON-V1` (from `execution_canonical.py`): NFC normalization of strings and object keys, lexicographic key sorting, compact JSON with `separators=(",", ":")`, no insignificant whitespace.
3. Domain-separate: prepend `f"{CANONICAL_JSON_VERSION}\n{record_type}\n{contract_version}\n"` where `record_type = "source-snapshot-reference"` and `contract_version = 1`.
4. Compute `hashlib.sha256(domain.encode("utf-8") + body.encode("utf-8")).hexdigest()`.

### 4.3 Retrieval recomputation

On read, the server:
1. Retrieves the stored `source_snapshot_sha256` and the individual body fields (evidence, investigation, remediation plan).
2. Recomputes the canonical SHA-256 using the same algorithm.
3. Compares the recomputed hash with the stored value. If they differ, the record is tampered and is rejected.

**Important**: Each prior phase's own canonical serialization and digest are preserved. The Phase 0.28 canonicalizer is used **only** for the new aggregate snapshot/proposal/idempotency/audit contracts as specified by their record type and contract version. Phase 0.25–0.27 bodies are **not** re-hashed or reinterpreted with ARES-CANONICAL-JSON-V1.

### 4.4 `SourceHashClaim` (client-supplied, never authoritative)

- `incident_id: Identifier`
- `evidence_sha256: Sha256Hex | None = None`
- `investigation_sha256: Sha256Hex | None = None`
- `remediation_plan_sha256: Sha256Hex | None = None`
- `claim_source: Literal["client"] = "client"`
- Must carry at least one digest field.
- Compared with server values only via `hash_claim_conflicts()` after server reconstruction. A non-empty conflict result is treated as a fail-closed conflict.

---

## 5. Column-Level Schema for the Four Additive Tables

The following tables are **additive** — they do not replace the existing `telemetry_observations`, `incidents`, `alerts`, `incident_events` tables. They are new tables for Phase 0.28.2.

### 5.1 `source_snapshots`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `snapshot_id` | TEXT PRIMARY KEY | NOT NULL, unique identifier (e.g., `"snapshot-1"`) |
| `incident_id` | TEXT NOT NULL | FK → `incidents.incident_id` |
| `incident_version` | INTEGER NOT NULL CHECK (incident_version >= 0) | Incident version at capture time |
| `incident_status` | TEXT NOT NULL CHECK (incident_status IN ('OPEN','INVESTIGATING','ESCALATED','RESOLVED')) | Incident status at capture time |
| `evidence_format_version` | INTEGER NOT NULL CHECK (evidence_format_version = 1) | Phase 0.25 format version |
| `investigation_format_version` | INTEGER NOT NULL CHECK (investigation_format_version = 1) | Phase 0.26 format version |
| `remediation_plan_format_version` | INTEGER NOT NULL CHECK (remediation_plan_format_version = 1) | Phase 0.27 format version |
| `evidence_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Server-computed evidence digest |
| `investigation_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Server-computed investigation digest |
| `remediation_plan_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Server-computed remediation-plan digest |
| `source_snapshot_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Aggregate hash over the exact immutable snapshot envelope and stored bodies |
| `captured_at` | TEXT NOT NULL | ISO 8601 UTC timestamp (RFC 3339) |
| `hashes_computed_by` | TEXT NOT NULL DEFAULT 'server' CHECK (hashes_computed_by = 'server') | Fixed to `"server"` |
| `UNIQUE(incident_id, incident_version)` | — | One snapshot per incident-version pair |

**Foreign key**: `incident_id` references `incidents(incident_id)` with `ON DELETE RESTRICT`.

**Check constraints** match the existing Pydantic contract shapes: `SourceSnapshotDigests` and `SourceSnapshotReference` enforce format versions = 1, SHA-256 hex length, and `hashes_computed_by = "server"`.

### 5.2 `operation_proposals`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `proposal_id` | TEXT PRIMARY KEY | NOT NULL, unique identifier (e.g., `"proposal-1"`) |
| `incident_id` | TEXT NOT NULL | FK → `incidents.incident_id` |
| `intent_proposal_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Canonical hash of the `OperationProposal` record |
| `source_snapshot_id` | TEXT NOT NULL | FK → `source_snapshots.snapshot_id` |
| `created_at` | TEXT NOT NULL | ISO 8601 UTC timestamp |
| `proposal_lifecycle_status` | TEXT NOT NULL DEFAULT 'PROPOSED' CHECK (proposal_lifecycle_status IN ('PROPOSED','AWAITING_APPROVAL','APPROVED','BLOCKED','CANCELLED')) | Proposal lifecycle state |
| `version` | INTEGER NOT NULL DEFAULT 1 CHECK (version >= 1) | Schema version within the proposal |

**Foreign keys**:
- `incident_id` references `incidents(incident_id)` with `ON DELETE RESTRICT`.
- `source_snapshot_id` references `source_snapshots(snapshot_id)` with `ON DELETE RESTRICT`.

**Check constraints** match the `OperationProposal` Pydantic contract: the proposal binds the source snapshot and exact intent, and its hash must recompute from its canonical content.

### 5.3 `request_idempotency`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `idempotency_key_sha256` | TEXT PRIMARY KEY | NOT NULL, length = 64, match `^[0-9a-f]{64}$` | SHA-256 of the scoped key + request payload |
| `scope` | TEXT NOT NULL | Serialized `RequestIdempotencyScope` (JSON) |
| `request_payload_sha256` | TEXT NOT NULL CHECK (length = 64, match `^[0-9a-f]{64}$`) | Canonical hash of the normalized caller request intent |
| `linked_resource_type` | TEXT NOT NULL CHECK (linked_resource_type IN ('proposal','execution')) | Type of linked resource |
| `linked_resource_id` | TEXT NOT NULL | Identifier of the linked resource |
| `response_reference` | TEXT NOT NULL | Reference returned to the caller |
| `created_at` | TEXT NOT NULL | ISO 8601 UTC timestamp |
| `expires_at` | TEXT NOT NULL | ISO 8601 UTC timestamp |
| `status` | TEXT NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE','TOMBSTONE')) | Record status |
| `tombstoned_at` | TEXT | ISO 8601 UTC timestamp (NULL when status='ACTIVE') |

**Check constraints** match the `RequestIdempotencyRecord` Pydantic contract: the SHA-256 never retains the raw key; status is either `ACTIVE` or `TOMBSTONE`; `expires_at` must be after `created_at`.

**Unique constraint**: `UNIQUE(scope, idempotency_key_sha256)` — the sha256 is derived from raw_key + scope, so the raw key never appears in any DB column.

### 5.4 `execution_audit_events`

| Column | Type | Constraints | Description |
|--------|------|-------------|-------------|
| `event_id` | INTEGER PRIMARY KEY AUTOINCREMENT | — | Surrogate key |
| `incident_id` | TEXT NOT NULL | FK → `incidents.incident_id` |
| `proposal_id` | TEXT | FK → `operation_proposals.proposal_id` (nullable) |
| `source_snapshot_id` | TEXT | FK → `source_snapshots.snapshot_id` (nullable) |
| `idempotency_key_sha256` | TEXT | FK → `request_idempotency.idempotency_key_sha256` (nullable) |
| `event_type` | TEXT NOT NULL CHECK (event_type IN ('proposal_created','proposal_blocked','source_snapshot_reconstructed','source_snapshot_validated','request_idempotency_replay','request_idempotency_conflict')) | Exact existing `AuditEventType` names only |
| `occurred_at` | TEXT NOT NULL | ISO 8601 UTC timestamp |
| `actor` | TEXT NOT NULL CHECK (actor IN ('system','operator')) | Actor type |
| `details` | TEXT NOT NULL | JSON string of bounded, optional, typed provenance (sorted tuple of `(key, value)` pairs) |
| `FOREIGN KEY (incident_id) REFERENCES incidents(incident_id) ON DELETE CASCADE` | — | — |
| `FOREIGN KEY (proposal_id) REFERENCES operation_proposals(proposal_id) ON DELETE SET NULL` | — | — |
| `FOREIGN KEY (source_snapshot_id) REFERENCES source_snapshots(snapshot_id) ON DELETE SET NULL` | — | — |
| `FOREIGN KEY (idempotency_key_sha256) REFERENCES request_idempotency(idempotency_key_sha256) ON DELETE SET NULL` | — | — |

**Check constraints** use **only** the existing `AuditEventType` literal values: `proposal_created`, `proposal_blocked`, `source_snapshot_reconstructed`, `source_snapshot_validated`, `request_idempotency_replay`, `request_idempotency_conflict`. No approval/dispatch/recovery audit events are added to 0.28.2 behavior.

**`details` column**: Stores a JSON string of sorted `(key, value)` pairs, bounded keys and values, no sensitive detail keys, no nested structures, no arrays. This matches the `AuditEvent` contract's `details` field.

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
        # Same scope/key: check if payload matches
        if existing.request_payload_sha256 == compute_request_payload_sha256(raw_key, scope):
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
                if existing2.request_payload_sha256 == compute_request_payload_sha256(raw_key, scope):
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
    except sqlite3.BusyError:
        # Retry with bounded backoff, max 3 attempts
        if retry_count < 3:
            sleep(retry_count * 0.1)
            return handle_idempotent_request(raw_key, scope, now)
        else:
            raise StoreError("could not acquire write transaction within busy timeout")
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
- **`BEGIN DEFERRED`** is the read transaction boundary: every statement sees one snapshot; without this, each `SELECT` would be its own implicit transaction and a concurrent commit could land between them.
- **SQLite does not provide multiple simultaneous writers or distributed/multi-node guarantees.** Only one writer can hold the lock at a time.
- **Transactions do not nest.** A migration runner must not call a method that starts its own `BEGIN IMMEDIATE` inside an already-open transaction. Use `SAVEPOINT` only when actual nested units are required.
- **Existing `IncidentStore._connect()` enables foreign keys before entering write transactions.** Preserve that order; do not attempt to change `PRAGMA foreign_keys` after a transaction has begun.

### 7.2 Migration runner algorithm

The migration runner uses `PRAGMA user_version` as the single authoritative application schema version.

```python
def migration_runner(db_path: Path, migration_id: str) -> str:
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
    
    # Rollback: if any step fails, rollback DDL and reset user_version
    # (See test: "failed migration rollback of DDL and version value")
```

### 7.3 Rollback specification

If a migration fails partway through:
1. **Roll back DDL changes**: The migration must be structured so that all DDL statements within the transaction can be rolled back by SQLite `ROLLBACK`.
2. **Reset `user_version`**: After `ROLLBACK`, explicitly set `PRAGMA user_version` back to its pre-migration value.
3. **Test requirement**: There must exist a test that verifies: "failed migration rollback of DDL and version value" — i.e., after a deliberate DDL failure, `user_version` is correctly restored and the database is in a consistent pre-migration state.

### 7.4 Schema validation (what the migration runner checks)

After applying DDL, the runner must validate:
- All expected columns exist in each table
- All expected indexes exist
- All expected foreign keys exist and reference correct tables
- All expected unique constraints exist
- All CHECK constraints are compatible with the Pydantic contract shapes
- Incompatible DDL raises a clear error; the migration does not silently proceed

---

## 8. Test-First Acceptance Matrix

Each row is a test that **must pass** before the architecture is considered validated. The tests are tied to invariants and failure modes.

| # | Test | Invariant / Failure Mode |
|---|------|--------------------------|
| T1 | Empty DB bootstrap to validated baseline and Phase 0.28.2 version | Baseline DDL applied only after proving genuinely empty; `user_version` set to 1 |
| T2 | Known unversioned Phase 0.27 database recognition with representative existing rows preserved | Strict legacy schema-shape check; rows preserved; `user_version` stamped to 1 |
| T3 | Partial/corrupt unversioned database rejection without auto-repair | Reject; do not let `CREATE TABLE IF NOT EXISTS` silently repair |
| T4 | Unexpected/future `user_version` rejection | Raise `StoreError`; do not attempt guess |
| T5 | Failed migration rollback of DDL and version value | After failed DDL, `user_version` restored to pre-migration value; database consistent |
| T6 | Repeated initialization is a no-op | `initialize()` idempotent; running twice produces same schema |
| T7 | Concurrent migration startup using independent connections/processes | Multiple processes can run migration; no corruption; `SQLITE_BUSY` handled |
| T8 | `PRAGMA foreign_keys=ON` applied before transaction and `foreign_key_check` after migration | FK enforcement on; verified after migration DDL |
| T9 | Schema validation catches missing columns, indexes, foreign keys, unique constraints, incompatible DDL | Automated schema validation step in migration runner |
| T10 | Source-body round-trip and all source/proposal/aggregate hashes recomputed on read | Retrieval recomputes `source_snapshot_sha256`; comparison with stored value |
| T11 | Tampered stored source body rejected | Stored `source_snapshot_sha256` != recomputed hash → reject |
| T12 | Client hash claims compared only after server reconstruction | `SourceHashClaim` compared via `hash_claim_conflicts()` after server rebuild |
| T13 | Same idempotency scope/key/request payload replays original proposal even if source state has since changed | Idempotency replay returns original proposal regardless of subsequent evidence changes |
| T14 | Same scope/key with different payload conflicts | Original proposal returned; `request_idempotency_conflict` audit event recorded |
| T15 | Same raw key in different scopes does not collide | `request_idempotency_key_sha256(raw_key="k", scope=s1)` ≠ `request_idempotency_key_sha256(raw_key="k", scope=s2)` |
| T16 | Concurrent same-key/same-payload requests create exactly one snapshot, proposal, idempotency row, and creation audit event | Exactly one of each; no duplicates even under concurrency |
| T17 | Concurrent same-key/different-payload requests yield one winner and one conflict | One proposal returned; one `request_idempotency_conflict` audit event |
| T18 | Failure injection after each insert proves all-or-nothing snapshot/proposal/idempotency/audit persistence | If any insert fails, all-or-nothing: nothing is committed |
| T19 | No raw idempotency key in any DB column, audit detail, logs, or raised error | SHA-256 hex only; raw key never persists |
| T20 | Request-idempotency record retained for the linked resource lifetime; tombstone prevents silent key reuse | TOMBSTONE status; future compaction retains tombstone |
| T21 | Audit update/delete denied by storage triggers and/or narrow insert-only store methods | Audit table is insert-only; no UPDATE/DELETE triggers allowed |
| T22 | `event_sha256` described as integrity checksum, never tamper-proof evidence | Documentation and test make this distinction clear |
| T23 | All Phase 0.25–0.27 hashes and behavior remain unchanged | Existing evidence/investigation/remediation digests unchanged |
| T24 | No new proposal/approval/execute/run/cancel/recovery/reconciliation HTTP routes | FastAPI route-table tests prove routes absent |
| T25 | No operation adapter, executable registry entry, or real-world mutation path | Registry remains empty; no executable loading |

---

## 9. Residual Risks and Explicit Non-Goals

### 9.1 Residual risks

1. **`user_version` vs. schema drift**: If the application code that reads the database assumes a certain schema shape but `user_version` is stale, reads may silently misbehave. The migration runner's schema validation step mitigates this, but cannot eliminate it entirely without a stricter versioning scheme.

2. **Concurrency anomalies under high load**: The `BEGIN IMMEDIATE` busy timeout (5 seconds) may cause `StoreError` under very high concurrent write load. The retry behavior is bounded; unbounded retries are not supported.

3. **Tombstone retention window**: The tombstone that prevents silent key reuse must be retained for the linked resource lifetime. If a compaction job purges tombstones too aggressively, silent key reuse could occur. The safe window must be explicitly documented and verified.

4. **Schema drift between `user_version` and actual code**: If a new code path reads the database without checking `user_version`, it may encounter unexpected schema. The acceptance tests (T9, T10) mitigate this but do not eliminate it.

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

- ✅ No repository files were modified (the document was written to `docs/phase-0.28.2-architecture-decisions.md` which is a new file, not modifying existing tracked files)
- ✅ No code/tests/migrations were implemented
- ✅ No branch, commit, push, or PR was created
- ✅ PR #18 was not changed (HEAD remains at `aaadb417b53cf64aebec011d8080ac5c6ea7e1ea1`)
- ✅ Phase 0.28.2 implementation has not started (this is a design-only deliverable)
- ✅ The document is standalone and reviewable

---

## Appendix A: SHA and Source Verification

| Artifact | SHA | Source |
|----------|-----|--------|
| `git rev-parse HEAD` | `aaadb417b53cf64aebec011d8080ac5c6ea7e1ea1` | `git rev-parse HEAD` in `/c/Users/deysa/ares-platform-governance` |
| `git rev-parse main` | `fd8ad12ec1e46d7ae2ced437aeae44afc6760a73` | `git rev-parse main` in workspace |
| `git log --oneline main..HEAD` | 26 commits from PR #18 branch, not on main | `git log --oneline main..HEAD` |
| `git merge-base HEAD main` | `65ffbea23bc043979d66fd2ec9984d9f9a69a227` | `git merge-base HEAD main` |
| Expected main SHA (task) | `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a` | Task specification — does not match live main |
| Post-merge CI run | `https://github.com/gm-prog/ares-platform/actions/runs/48530142474` | Task specification |

---

## Appendix B: Primary Source Citations

- **SQLite PRAGMA documentation** (user_version vs. schema_version): <https://www.sqlite.org/pragma.html>
- **SQLite transaction documentation** (BEGIN IMMEDIATE, writer serialization, SQLITE_BUSY, non-nested transactions): <https://www.sqlite.org/lang_transaction.html>
- **AWS Builders' Library** (making retries safe with idempotent APIs, request identifiers, semantic replay, different-payload conflict): <https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/>
- **ARES-CANONICAL-JSON-V1** documentation and rules: `services/incident_service/execution_canonical.py`
- **Phase 0.28.1 contracts and state invariants**: `docs/phase-0.28.1-contracts-and-state-invariants.md`
- **ARES Phase 0.28.1 architecture review**: completed review; report contains baseline inaccuracies to be corrected

*Direct source facts are distinguished from design recommendations. Unresolved ambiguities are identified rather than papered over.*