# Phase 0.28.2 — Implementation Authorization Record

**Status: IMPLEMENTATION AUTHORIZED — §2.1 ONLY (owner grant recorded
2026-12-25; Owner: `gm-prog`).** Implementation may begin within the
authorized §2.1 scope, starting with Phase 0b. Phase 0b must pass its
acceptance and independent-review gates before Phase 1 starts or merges.
This grant does **not** authorize production deployment, production
migration, production identity enablement, or any production-state change.

**Preserved owner decisions (unchanged by this record):** OD-1(A)
`PRAGMA user_version` sole schema-version authority + exact shape
validation; OD-2(A) trusted server-side internal `ActorContext` only, no
production identity provider in this phase (B rejected, C not selected);
OD-3(A) internal-only proposal creation, no public HTTP endpoint (B
rejected); OD-4(A) no migration-ledger table (both B variants rejected).
OD-1 and OD-4 remain separate decisions; neither implies the other.

**Evidence baselines (pinned, read-only):**

- Product source: main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`.
- Architecture addendum:
  `review-artifacts/phase-0.28.2-architecture-decisions.md` on review-branch
  baseline `abb611042bccb89b12b532609b03eac1b41153f0` (see its Owner
  Decision Register at the document head and §9.3 “Gate”; stable headings
  are used deliberately instead of mutable line numbers).
- Owner Decision Brief:
  `review-artifacts/phase-0.28.2-owner-decision-brief.md` on the same
  review-branch baseline.
- Readiness audit: delivered in session, status CONDITIONALLY READY. Its
  conditions were the six owner choices in §3 of this record; all six
  were explicitly resolved by the 2026-12-12 Owner Decision Session and
  are recorded in §3. At the time the readiness audit was delivered,
  implementation was unauthorized. The owner's separate §2.1
  implementation grant is now explicitly recorded in §9 item 7 and the
  final authorization block.

**How to read this record.** Claims are tagged **[Verified]** (confirmed
at the pinned sources), **[Design requirement]** (specified in the addendum;
not implemented), **[Required safeguard — not implemented]**, or
**[Owner choice]** (an owner-selection point; consult the applicable choice entry in Section 3 for its recorded status and outcome).
No evidence, test result, or trust mechanism is invented.

---

## 1. Verified baseline facts

- **[Verified]** At pinned main, `IncidentStore.initialize()` runs
  `CREATE TABLE IF NOT EXISTS` baseline statements and stamps no version
  (`services/incident_service/store.py:341-350`); no `user_version`
  anywhere in `services/` at the pin. The migration primitives the design
  builds on exist: `_connect` (`store.py:288`, `isolation_level=None`,
  enables `foreign_keys`/busy timeout before yield), `_write`
  (`store.py:311`, sole `BEGIN IMMEDIATE` owner, rollback on error),
  `BUSY_TIMEOUT_SECONDS = 5.0` (`store.py:47`).
- **[Verified]** `IdentityProvider` and `ExecutionClock` are Protocols
  only (`services/incident_service/execution_capabilities.py:62-81`;
  module header lines 1–5: contracts only, nothing implemented). The only
  implementations at the pin are test doubles (`DummyIdentityProvider`
  returning `None`, `DummyClock`,
  `services/incident_service/test_execution_capabilities.py:30-35, 62-67`).
  `ActorContext` is a data contract, not authentication proof; Pydantic
  validation and `frozen=True` do not authenticate a caller
  (`execution_contracts.py:524-539`). A Protocol is a shape, not a sandbox
  (`execution_capabilities.py:19-29`).
- **[Verified]** `services/incident_service/main.py` at the pin has 13
  route decorators, 11 `Depends(get_store)`, no `add_middleware`, no
  authentication dependency, and no proposal route; `get_store` returns
  the process-wide store and is not authentication. Deployment-level
  controls (reverse proxy, network policy, mTLS) are **unverified** —
  nothing in the repository evidences them.
- **[Verified]** `pyproject.toml:10` sets `requires-python = ">=3.10"`;
  no project SQLite minimum is pinned anywhere.
- **[Verified]** Runtime/runtime-inventory evidence (Readiness Investigation
  at `ed6875c…`): CI runs Python 3.10 on floating `ubuntu-latest` /
  `windows-latest` runners (`.github/workflows/ci.yml:26,35,71,80`);
  the incident container is `python:3.11-slim` with **no digest pin**
  (`services/incident_service/Dockerfile:1`); the only evidenced deployment
  target is local Compose (`docker-compose.yml:44-61`, loopback-bound
  ports, named volume, DB at `/app/data/runtime/ares.db`); no
  Kubernetes/Terraform/Helm/systemd manifests exist in the repository.
  **No evidenced runtime attests its SQLite version** — nothing in repo,
  CI, or containers records `sqlite3.sqlite_version`, and versions float
  with runner/image rebuilds. The 3.7.15 floor is a CPython-3.10 build
  minimum, not evidence of any deployed version, and **3.7.15 has not
  been tested**.
- **[Verified]** Python lifecycle (accessed 2026-12-12): Python **3.10
  reached end-of-life on 2026-10-01** (final release 3.10.22; no further
  security updates); 3.11 is security-only until 2027-10; 3.13/3.14/3.15
  have longer runways (<https://devguide.python.org/versions/>;
  <https://www.python.org/downloads/release/python-31022/>). The pinned
  floor `>=3.10` (`pyproject.toml:10`) therefore permits an unsupported
  interpreter, CI tests **only** EOL 3.10, and the shipped containers run
  floating tags (incident/anomaly/payment `python:3.11-slim`; base
  `python:3.10-slim`) — tested runtime ≠ shipped runtime, project-wide
  across all four service images. The anomaly service
  also carries an unpinned CPU PyTorch dependency
  (`services/anomaly_service/requirements.txt`); PyTorch 2.15 supports
  Python 3.11–3.15 and drops 3.10
  (<https://pytorch.org/blog/pytorch-2-15-release-blog/>, accessed
  2026-12-12) — resolved-version compatibility must be re-verified for
  any chosen floor. This is **Owner Choice 6** (§3), separate from the
  SQLite minimum (Choice 2); no runtime file is changed by this
  authorization record, while implementation changes are authorized
  under §2.1 item 1 only when supported by their own build and test
  evidence.
- **[Design requirement]** Addendum §8 items 1–143 are future acceptance
  specifications. **None have been run.** No DDL has been executed and no
  database migrated for Phase 0.28.2. Addendum §10 ticks record design
  review, not executed tests (see §7 below).

## 2. Authorized implementation scope and explicit non-goals

### 2.1 Authorized scope (subject to recorded choices and phase gates)

1. **Phase 0 runtime-support alignment** (first implementation work package,
   before migration foundations; §5 Phase 0b, §6 item 6): implementing the
   recorded Choice 6 policy (§3) — raise the `pyproject.toml` support floor
   to `requires-python >=3.13`; align CI to the decided floor and to the
   actual runtime of each service image; update all four service
   Dockerfiles (`incident_service`, `anomaly_service`, `payment_service`,
   `base_service`) to a per-service container Python chosen only after
   per-service dependency/platform verification (including the resolved
   CPU PyTorch dependency for anomaly; 3.14/3.15 evaluated on evidence,
   newest not auto-selected); include **only** the necessary per-service
   dependency manifests, requirements, constraints, and lockfiles needed
   to support the selected Python runtimes — each such change justified
   by a demonstrated compatibility requirement, unrelated dependency
   upgrades excluded, and resolved dependency versions verified through
   actual image builds and tests (no dependency file or version is
   asserted here); pin each image's base **by digest** under the
   recorded owner-approved on-demand, owner-directed per-image re-pin
   policy (§3 Choice 6; approval dated 2026-12-25) — Phase 0b initial
   compliance requires the future evidence artifact to cite that
   recorded policy and approval and to evidence initial policy
   compliance; subsequent re-pin compliance is evidenced only when a
   re-pin event becomes due or is triggered, under the
   ongoing-compliance rules below (no digest, resolved version, or
   test result is asserted by this record; the implementation grant is
   recorded in §9 item 7 and the final authorization block). Phase 0b
   distinguishes **initial compliance** (all four service images built
   from base-image references pinned by digest, policies documented
   and owner-approved, initial images compliant, and the re-pin
   requirement for the exit gate met) from **ongoing
   compliance** (subsequent re-pin events evidenced when triggered or
   due, with an explicit record when no event is yet due). The one
   consistent initial-compliance re-pin requirement at the Phase 0b exit
   gate is: Any re-pin due by the Phase 0b exit gate must be completed.
   Missing initial-compliance evidence, a non-compliant initial image,
   or failure to meet that requirement blocks Phase 0b. In CI, build all four service
   images, run appropriate compatibility/smoke tests **inside each built
   image**, and verify the actual Python runtime **inside each built
   image**; host-only tests do not satisfy this requirement. Record the
   required per-image runtime evidence in the future artifact specified
   in §6 item 6, `review-artifacts/phase-0.28.2-phase-0b-runtime-evidence.md`
   (specified here, **not created by this record**), as four
   identifiable image records covering: the built service-image
   reference and digest (the exact built service-image digest tested
   by CI), stated separately from the base-image reference and digest;
   selected Python runtime; recorded re-pin policy and effective date;
   recorded explicit owner approval with approver identity and decision
   date; in-image
   compatibility/smoke test results and the verified actual Python
   runtime version inside the built image, each bound to that exact
   built service-image digest; and build, compatibility, and
   re-pin evidence references (incident-image SQLite diagnostics per
   Choice 2 remain incident-specific). This item is part of the §2.1
   scope, so the recorded final grant (scope: §2.1 only) covers it,
   including the explicitly listed dependency changes above; the
   Choice 6 policy decision alone does not implement or authorize it
   (see §2.2). The owner-approved on-demand, owner-directed per-image
   re-pin policy and its approval dated 2026-12-25 are recorded in §3
   Choice 6. Actual image digests, resolved dependency versions, build
   results, and test results are not yet established and require
   implementation evidence; they are not outstanding owner-approval
   items.
2. **Migration runner** per addendum §3.8/§7: exact-shape classification of
   `user_version` 0/1/2, single `BEGIN IMMEDIATE` transaction, separate-`if`
   progression to v2 in one invocation, verify-before-COMMIT, bounded busy
   classification (§7.4), and the §7.5 helper contracts
   (`is_database_empty`, `validate_baseline_schema`,
   `validate_phase_0_27_schema_shape`,
   `apply_0_28_2_additive_migration`, `verify_schema`).
3. **SQLite compatibility protocol** per §7.6 (positive result-shape
   detection; `main.sqlite_master` catalog; documented fallbacks; fail
   closed when a required property cannot be proven) — breadth subject to
   Owner Choice 2 (§3).
4. **Additive persistence** per §§4–5: `source_snapshots` (19 columns, three
   bodies, legacy + additive digests, aggregate envelope), `operation_proposals`,
   `request_idempotency`, `execution_audit_events` (append-only triggers,
   `ON DELETE RESTRICT`, no lifecycle columns, no polymorphic FK).
5. **Replay validation** per §4.3 stages A–F in order, including stage-D
   semantic body-to-row binding against captured row metadata only.
6. **Internal coordinator** per §6: server-derived idempotency scope from
   trusted `actor_id`, B0 existence probe + locked re-read, creation
   freshness inside the write transaction, blocked-event transaction only
   after confirmed rollback, exactly-one audit event per outcome class.
7. **Acceptance suite** implementing §8 items 1–143 as future tests
   (NOT RUN by this authorization record), plus the additions in §6 below.

### 2.2 Explicit non-goals (require separate design + authorization)

- No public HTTP proposal/approval/execute/cancel/recovery endpoint (OD-3(A)).
- No production identity provider (OD-2(A)); no trusting client-supplied identity.
- No approval creation/consumption, dispatch, adapters, verifier, recovery
  worker, queue, or real-world operation capability.
- No changes to Phase 0.25/0.26/0.27 semantics; `RemediationPlan` flags unchanged.
- No migration ledger (OD-4(A)); no idempotency GC/tombstone compaction;
  no proposal-lifecycle persistence.
- No securing, modifying, or certifying existing HTTP routes; no deployment
  changes or deployment-control claims. (Phase 0 runtime-support alignment
  under §2.1 item 1 covers repository CI/container definitions only; it is
  not production-deployment authorization — see §9 items 6–8.)
- No project-wide SQLite minimum version is adopted: Owner Choice 2 was
  recorded as defer, so the project-wide SQLite minimum version remains
  **UNAPPROVED**. Owner Choice 6 was
  recorded on 2026-12-12, accepting `requires-python >=3.13` with
  project-wide CI/container alignment, per-service dependency/platform
  verification, and per-image digest pinning/re-pin cadence as the Python
  support policy. **Policy decision vs implementation grant, stated
  precisely:** recording Choice 6 decided the Python support policy and
  satisfied the policy-decision prerequisite; it did not implement or
  authorize any `requires-python`, CI, Dockerfile, dependency-manifest,
  requirements, constraint, or lockfile change. Those changes are implementation work scoped in §2.1 item 1 (Phase 0 runtime-support alignment) and are authorized only to the extent covered by the explicit implementation grant recorded in §9 item 7 and the final authorization block (scope: §2.1 only); its Phase 0b evidence record is the
  future artifact specified in §6 item 6. Runtime/CI/container changes
  **beyond** §2.1 item 1 remain non-goals requiring separate design +
  authorization.
  The CPython 3.13 SQLite build requirement is not an ARES SQLite minimum.
- **No direct commits to `main`.** Implementation changes must use
  reviewed pull requests and satisfy the recorded phase, CI, and
  independent-review gates. This authorization-record PR itself may
  merge through the normal repository review process once its own
  review requirements are satisfied; its merge does not establish
  Phase 0b completion or any production authorization.

### 2.3 First-deployment posture **[Owner Choice 5 confirmed 2026-12-12]**

**Recorded posture: single-node first deployment.** One active incident-manager
instance; its SQLite database on local persistent storage on the same host
(the Compose named-volume shape already evidenced at `docker-compose.yml:54-55`).
**Prohibited** for this phase: shared/network filesystems for the database
file, and multi-host direct database access. **Rationale, stated precisely:**
WAL requires all processes on the **same host** (its shared-memory
`wal-index` does not work over a network filesystem) and permits only
**one writer at a time**, but multiple same-host processes/connections can
coordinate through SQLite and serialize writes — so single-*instance* is
**not** a SQLite mandate. It is an **ARES application-level conservative
deployment policy** because no multi-instance coordination is designed or
tested in this phase (per-connection handling in `store.py`, bounded
5-second busy policy, process-wide singleton store). The local Compose
shape evidences a development topology only, not a production topology.
See References.

**PostgreSQL evaluation trigger (future, separate evaluation — not in this
phase):** re-evaluate persistence technology when any of these becomes a
real requirement: multi-host/shared operational data; multiple replicas
needing shared writes; sustained writer contention beyond the bounded busy
policy; or availability/throughput requirements beyond what a single-host
SQLite store can credibly provide. **Relaxing the single-instance rule**
is a separate future path requiring its own multi-instance coordination
design, concurrency/locking/busy-behavior tests, and architecture review
— not authorized here. Until a trigger fires, keep the persistence
boundary exactly as designed (SQLite via the store layer);
**no speculative ORM or generalized database abstraction** is proposed.

## 3. Owner choices and decisions recorded 2026-12-12

### Owner Choice 1 — F1 / OD-2 safeguards placement

**Option A (recommended): privileged production proposal creation stays
disabled in Phase 0.28.2.** Implementation covers internal/test composition
only. Production proposal creation remains disabled (fail-closed: no
trusted producer ⇒ no privileged creation) until a trusted server-side
producer, production `test_identity` rejection, and trusted-clock expiry
checks are separately specified, implemented, and tested under a **separate
future identity-enablement milestone** (separate design + separate owner
authorization; named here so the deferral is auditable, not created by
this record). **Required acceptance proof under Option A:** an automated
test of the **actual production-reachable composition/surface** proving no
production path can create proposals in this phase: no production route,
dependency, service registration, or startup composition in the production
wiring (e.g., `main.py` app construction as deployed) exposes a
proposal-creation entry point. The test attempts creation through **every
production-reachable entry point** exposed by that composition and asserts
**zero persisted mutation** across the full inventory — `source_snapshots`,
`operation_proposals`, `request_idempotency`, `execution_audit_events`
(including blocked/replay events), and any `sqlite_sequence` change from
attempted inserts. Physical DB-file/WAL **byte identity is not asserted**
(reads, checkpoints, and WAL housekeeping may alter bytes without any
persisted-state mutation). **Threat-model boundary, stated plainly:**
`ActorContext` is data, not authentication proof, and Pydantic validation,
`frozen=True`, Protocol conformance, factory-only construction, or a
missing provider registration do not create an in-process security
boundary. A hand-constructed `ActorContext` passed directly to an imported
coordinator function inside the trusted process is therefore **not**
required to be rejected — arbitrary code already executing in-process is
outside the external-caller threat model, and no secret constructor,
sealed object, Protocol sandbox, or other fake provenance mechanism is
invented to pretend otherwise. (If a future design ever specifies a
concrete, enforceable boundary making such a direct call untrusted, this
proof must be revisited under that design.) This test must stay green
until the identity-enablement milestone deliberately replaces it under its
own authorization. *Recommendation
basis:* OD-2(A) excludes a production IdP, and no valid non-IdP trust
source is currently evidenced in the repository. This recommendation would
change only if a concrete non-IdP trust source is evidenced — e.g., a named
server-side component that authenticates/authorizes before constructing
`ActorContext`, with its deployment attestation — presented in a follow-up
design, not asserted here.

**Option B: make the safeguards explicit Phase 0.28.2 deliverables.** The
producer, production `test_identity` rejection, and trusted-clock expiry
enforcement are implemented and tested in this phase under a credible,
separately specified trust mechanism. This expands scope and risk; the
mechanism must be specified (component, authentication before construction,
composition rejection point, clock source/failure behavior) and separately
reviewed before implementation. Option B does **not** introduce a
production IdP (OD-2(A) preserved) and does not authorize itself.
**Dependency (not bypassable by the overall authorization checkbox):**
even if Choice 1-B is selected and implementation is granted below, the
related producer/`test_identity`/clock work (§5 Phase 4) may not begin
until that non-IdP trust mechanism is separately specified and reviewed;
selecting B records the direction only — it is not, by itself, approval
of any particular mechanism.

Either way: `ActorContext`, Pydantic, `frozen=True`, and Protocols are not
authentication or sandboxing; client JSON must never create a privileged
context; missing trusted context fails closed with no synthesized fallback.

**Owner choice — Choice 1: ☑ A ☐ B ☐ Defer. Decision: Option A —
privileged production proposal creation disabled throughout Phase 0.28.2;
production identity enablement deferred to a separate, independently
designed and authorized milestone (owner decision session, 2026-12-12).**

### Owner Choice 2 — F3 / SQLite compatibility posture

**Recommended: defer the minimum-version decision.** Retain §7.6 as
designed (positive shape detection, fallbacks, fail-closed) pending a
separate explicit minimum-version decision. **Nothing here invents a
minimum, and nothing claims deployed SQLite versions or a 3.7.15 runtime
were tested** — per §1, deployed versions are unattested and 3.7.15 has
not been executed. Required regardless of deferral: future CI must execute
runtime diagnostics **inside the built incident-manager image** (not only
on the runner host — runner-only diagnostics are insufficient for the
container runtime), recording Python version, `sqlite3.sqlite_version`,
`sqlite3.sqlite_version_info`, and the tested image identity/digest;
simulated PRAGMA-shape tests must cover the fallback paths; and
unprovable capabilities must fail closed. This is a future acceptance
requirement only: no CI/Dockerfile is modified now, no version is claimed
tested, and no SQLite minimum is implied. **Selecting “defer” here is
itself a valid, complete recorded choice — it creates no minimum version,
implies none, and leaves the separate SQLite-minimum decision
UNAPPROVED** until/unless the owner later decides it by a separate record.

**Option B (decide a minimum now, separately):** the owner decides a
project-wide minimum SQLite version through its own decision record; only
then may §7.6 be narrowed to that floor. Until/unless that happens:
`pyproject.toml` is unchanged, no minimum is implied anywhere, and the
separate SQLite-minimum decision remains **UNAPPROVED**.

**Additional requirement under either option (all probes, not only
`foreign_keys`):** every scalar migration/verification probe that the
design expresses as `…fetchone()[0]` must handle a **no-row / `None` /
malformed result** as an explicit bounded `StoreError` — never an unchecked
`TypeError`/`IndexError`, never treating absence as success. The complete
identified set (addendum §3.8 probe table): `PRAGMA foreign_keys`;
`SELECT json_valid('{}')`; initial `PRAGMA user_version`; post-migration
`PRAGMA user_version`; and the §7.6.3 fallback `SELECT COUNT(*)` FK
violation count. Transaction boundaries: pre-DDL probes (`foreign_keys`,
`json_valid`) fail **before** any transaction opens or DDL runs;
in-transaction probes (both `user_version` reads, fallback count) raise
inside the transaction and roll back completely. Simulated
cursor/result-shape tests prove helper logic against synthetic shapes
only — they are **not** evidence that an old SQLite runtime was executed,
and no such claim may be made. The §7.6 capability-detection/fallback
design is preserved unchanged; this adopts no SQLite minimum.

**Owner choice — Choice 2: ☑ Defer minimum decision (recommended)
☐ Decide minimum now (separate record). SQLite minimum: ☑ none adopted
☐ (specify version, separate record). Decision: Defer minimum decision —
retain §7.6 as designed (positive result-shape detection, documented
fallbacks, fail closed); no project-wide SQLite minimum adopted; the
separate SQLite-minimum decision remains UNAPPROVED; future in-image
diagnostics, simulated PRAGMA-shape tests, and bounded `StoreError`
handling for all scalar probes preserved (owner decision session,
2026-12-12).**

### Owner Choice 3 — F5 hardening requirements (**recommendation: accept as binding**, split by trust boundary)

**In Phase 0.28.2 under either Choice 1 option (internal/test composition
hardening — binding now):**

- **Injected clock:** coordinator timestamps/freshness derive from an
  injected `ExecutionClock`; the caller-controlled `now: datetime`
  parameter in the addendum pseudocode is removed from the implemented
  coordinator contract (test harnesses may inject fixed clocks).
  Unavailable/untrusted/failing clock ⇒ fail closed before privileged use.
- **No security-relevant `assert`:** scope/actor agreement and similar
  guards (addendum pseudocode lines 1436, 1484–1486) raise explicit
  bounded runtime errors; `assert` is not a control (it vanishes under `-O`).
- **Required in-phase tests:** clock-unavailable, clock-untrusted/
  failing-clock, and scope-mismatch cases each fail closed with **zero
  persisted mutation** (inventory as defined in Choice 1-A).
- **Test-harness expiry semantics:** harness `ActorContext` values may
  carry `expires_at` as data for fixed-clock test doubles; Phase 0.28.2
  defines no production expiry enforcement and no test may claim to prove
  production identity or production expiry behavior.

**Deferred to the separate future identity-enablement milestone under
Choice 1-A (NOT Phase 0.28.2 acceptance tests):** production trusted
server-side producer; production `test_identity` rejection; required
actor expiry (present and later than trusted production `now_utc()`);
production trusted-clock wiring/expiry enforcement. Under Choice 1-B these
items are in-scope only as §5 Phase 4 work **after** the separately
specified/reviewed non-IdP trust-mechanism prerequisite — selecting B or
granting bounded implementation does not bypass it.

**Owner choice — Choice 3: ☑ Accept as binding (as split above) ☐ Amend ☐ Defer.**
**Decision: Accept as binding, split by trust boundary — in-phase: injected
`ExecutionClock` (caller-controlled `now: datetime` removed), fail closed on
unavailable/untrusted/failing clock, no security-relevant `assert`,
clock/scope-mismatch tests proving zero persisted mutation, harness expiry
not production proof; under Choice 1-A deferred to the identity-enablement
milestone: production trusted producer, production `test_identity`
rejection, required actor expiry, production trusted-clock wiring (owner
decision session, 2026-12-12).**

### Owner Choice 4 — Production rollback / backup posture **[Owner choice recorded 2026-12-12; operational policy values pending]**

**Recorded decision (2026-12-12): Confirm the documented recovery posture
as-is.** The binding sequence: maintenance mode (stop new writes and drain
active writers before backup); `Connection.backup()` snapshot stored
**outside the source volume**; backup verified (integrity check, exact
schema/`user_version` inventory, required data inventory); **writes blocked
through migration, verification, and successful commit**; restore +
migration rehearsed on a scratch copy before any production migration;
**no automatic downgrade path**.

- ☑ **Confirm** the documented maintenance-mode `Connection.backup()`
  sequence above.
- ☐ **Specify an owner-approved alternative** with its safeguards recorded
  here / in an attached record: ______________________________________
  (an alternative that weakens any element above requires separate review
  before it can be relied on).
- ☐ **Defer** — the **production-migration gate remains closed** until this
  choice is recorded.

**Fail-closed failure branches (part of the documented sequence; see §5):**
backup creation/completion/close or verification failure ⇒ do **not** begin
migration, writes stay blocked, source DB preserved, source state validated
before any write release — and if source state cannot be proven safe, remain
in maintenance mode and require operator escalation. Migration failure ⇒
confirm rollback, re-validate the original schema/`user_version`/data state,
and release writes **only** if the original state is proven usable;
uncertain rollback/state ⇒ stay blocked and use the rehearsed restore
procedure (no automatic downgrade). The maintenance/write gate must be
enforced by the **application/service composition**, not operator discipline
alone; direct external DB writers are outside the supported operational
model. `Connection.backup()` itself does not freeze subsequent writes — the
application gate provides the freeze. The backup must be **complete and
closed** before integrity/schema/`user_version`/data verification begins.

**Operational policy values (owner/operational decisions — no values are
invented or pre-filled here).** Each must be **settled and recorded before
any production migration**; deferring any of them keeps the production gate
closed even though implementation is authorized under §2.1:

- Retention: ______________
- Encryption / access control for backups: ______________
- RPO (recovery point objective): ______________
- RTO (recovery time objective): ______________

**Owner choice — Choice 4: ☑ Confirm ☐ Alternative (recorded) ☐ Defer.
Decision: Confirm the documented maintenance-mode `Connection.backup()`
sequence as-is — writer draining, verified backup outside the source
volume, writes blocked through migration/verification/commit, scratch-copy
restore rehearsal, no automatic downgrade, all fail-closed branches
unweakened (owner decision session, 2026-12-12). Policy values settled
(required before production migration): ☐ all four recorded above
☑ not yet — production gate closed (retention, encryption/access, RPO, RTO
left blank pending separate operational decisions).**

### Owner Choice 5 — Deployment posture **[Owner choice confirmed 2026-12-12]**

**Recorded decision (2026-12-12): Confirm the first-deployment posture
as-is.** The confirmed posture: **one active incident-manager instance**;
SQLite on **local persistent storage on the same host**; **shared/network
filesystems for the database file are prohibited**; **multi-host direct
database access is prohibited**. Rationale (§2.3): same-host/no-network-FS
is a genuine WAL constraint (one writer at a time; multiple same-host
processes could otherwise serialize through SQLite), while the
single-instance rule is an **ARES application-level conservative policy**
(no multi-instance coordination designed/tested), not a SQLite mandate;
relaxing it requires a separate coordination design + concurrency tests +
architecture review. The PostgreSQL evaluation triggers in §2.3 are
preserved unchanged; confirming this posture introduces **no database
migration and no generalized database abstraction**.

- ☑ **Confirm** the single-active-instance / local same-host-storage
  posture and its restrictions above.
- ☐ **Specify an alternative** — recorded here: ________________________
  An alternative posture **requires separate architecture review** and is
  **not** authorized by marking this box.
- ☐ **Defer** — the **production-deployment gate remains closed** until
  this choice is recorded.

**Owner choice — Choice 5: ☑ Confirm ☐ Alternative (separate review
required) ☐ Defer. Decision: Confirm single-active-instance / local
same-host-storage posture — shared/network FS and multi-host DB access
prohibited; PostgreSQL triggers preserved; relaxation only via separate
coordination design + concurrency tests + architecture review;
single-instance is ARES conservative policy, not a SQLite mandate (owner
decision session, 2026-12-12).**

### Owner Choice 6 — Python runtime support and CI/container alignment **[Owner choice accepted 2026-12-12; image re-pin policy and §2.1 implementation grant recorded 2026-12-25]**

**[Verified]** Python 3.10 reached end-of-life **2026-10-01** (final
release 3.10.22; no further security updates); 3.11 is security-only until
2027-10 (<https://devguide.python.org/versions/>;
<https://www.python.org/downloads/release/python-31022/>, accessed
2026-12-12). Pinned baseline: `requires-python = ">=3.10"`
(`pyproject.toml:10`), CI selects only 3.10 on floating runners
(`ci.yml:35,80`), incident container is floating `python:3.11-slim` with
no digest (`Dockerfile:1`) — tested runtime ≠ shipped runtime.
**[Verified]** CPython 3.13's `sqlite3` docs state the extension requires
SQLite **3.15.2+** to build (<https://docs.python.org/3.13/library/sqlite3.html>,
accessed 2026-12-12): a CPython build fact, **not** an ARES SQLite
minimum — Choice 2 remains separate and UNAPPROVED, and no SQLite policy
change is authorized here. **[Verified]** PyTorch 2.15 supports Python
3.11–3.15 and drops 3.10 (<https://pytorch.org/blog/pytorch-2-15-release-blog/>,
accessed 2026-12-12); this repo's CPU `torch` requirement is unpinned, so
compatibility must be verified against the resolved version.

**Recorded owner decision (2026-12-12): Accept the engineering recommendation below.**

- Project support floor **`requires-python >=3.13`** (supported release
  with a longer security runway than 3.12).
- **Project-wide coverage:** CI tests the selected minimum Python **and**
  the actual runtime of **each** service image — `incident_service`,
  `anomaly_service`, `payment_service`, `base_service` — including CI
  build coverage for every image (pinned CI currently builds only base +
  incident-manager), not the incident-manager image alone. (Choice 2's
  in-image *SQLite* diagnostics remain incident-service-specific; Python
  runtime coverage is project-wide.)
- Each image's container Python release chosen only after verifying that
  service's direct runtime dependencies and supported platforms —
  including the CPU PyTorch dependency (anomaly) and supported platforms;
  evaluate current supported 3.14/3.15 releases on evidence rather than
  assuming the newest is compatible. A supported-version alternative to
  the 3.13 floor may be recorded only with dependency/lifecycle evidence
  attached.
- **Each** service image's base image pinned **by digest**, with a defined
  controlled security-update/re-pin cadence per image.

Python 3.10 must not remain the default recommendation. Any exceptional
temporary EOL acceptance requires a separately explicit, **time-bounded**
owner risk record with an expiry — it must not be inferred from silence,
publication, or marking any other choice. **The Python support-floor decision was recorded on 2026-12-12 and
satisfies this owner-decision prerequisite for implementation consideration.**
The Choice 6 decision alone did not authorize implementation or alter
Choice 2 (SQLite) or the Choice 4/5 production gates; the separate §2.1
implementation grant is now recorded in §9 item 7 and the final
authorization block. No `pyproject.toml`, CI, Dockerfile, or requirement
is changed by this authorization record itself.

- ☑ **Accept recommendation** (`>=3.13` floor + CI/container alignment +
  digest pinning/cadence as above).
- ☐ **Alternative supported floor** (record version + dependency/lifecycle
  evidence): ______________________________________________________
- ☐ **Temporary EOL acceptance** (requires explicit time-bounded risk
  record with expiry date recorded here): _________________________
- ☐ **Defer** — **implementation cannot be granted** while this option is
  marked (see final authorization block); implementation may not begin
  until a satisfying option above is recorded instead.

**Owner choice — Choice 6: ☑ Accept recommendation ☐ Alternative
(evidence recorded) ☐ Temporary EOL acceptance (time-bounded record)
☐ Defer. Decision: Accept recommendation — `requires-python >=3.13`
project-wide floor; CI on floor + build/test all four service images with
in-image Python recorded; per-service dependency/platform verification
(incl. resolved CPU PyTorch; 3.14/3.15 evaluated on evidence, newest not
auto-selected); per-image digest pinning + re-pin cadence; no Python 3.10
in CI/any image absent a separate time-bounded EOL risk record; Python
floor distinct from Choice 2 (SQLite minimum remains deferred/UNAPPROVED;
CPython 3.13 SQLite build requirement is not an ARES minimum) (owner
decision session, 2026-12-12).**

**Owner-directed image re-pin policy — recorded 2026-12-25 (Choice 6 cadence/trigger policy).**
This is an on-demand engineering policy, not a recurring maintenance contract.

- **No fixed schedule.** No fixed monthly, quarterly, or other
  calendar-based re-pin schedule applies.
- **Owner-requested reviews.** The owner may request an image review or
  re-pin at any time and as frequently as desired.
- **Review triggers.** Reviews are triggered by: relevant Python
  patch/security releases; official base-image security rebuilds;
  applicable OS CVEs; runtime support/EOL changes; dependency security
  issues affecting an image; and owner instructions.
- **Per-image evaluation.** Each of the four service images
  (`incident_service`, `anomaly_service`, `payment_service`,
  `base_service`) is evaluated independently.
- **Re-pin decision and record.** Re-pin when required by the trigger or
  owner decision. If a triggered review does not result in re-pinning,
  record the reason and the risk decision.
- **Record required.** Record the review date, trigger, old and new
  base-image digest, resulting service-image digest, runtime, and
  verification evidence.
- **No production change.** No automatic deployment or production change
  is made under this policy.

**Policy approval: explicit owner approval recorded, dated
2026-12-25. Approver identity: `gm-prog`.** This approval covers the
image re-pin policy. The separate implementation grant is now recorded
in §9 item 7 and the final Implementation authorization block. Production
deployment and migration remain separately gated and unauthorized.

**Owner decision session record (2026-12-12):** Choices 1–6 explicitly
selected and recorded above — 1: A (production creation disabled); 2:
Defer minimum (none adopted, SQLite minimum UNAPPROVED); 3: Accept as
binding (split by trust boundary); 4: Confirm documented backup sequence
(four policy values blank — production-migration gate closed); 5: Confirm
single-instance/local same-host posture; 6: Accept recommendation
(`>=3.13` floor). No implementation authorization and no production
authorization had been granted or marked at the close of that 2026-12-12
session. The implementation grant is now recorded below; production
remains separately gated and ungranted.

## 4. Contract-wording reconciliation (documentation only — no source edited by this record)

**Mismatch [Verified]:** `execution_capabilities.py:75` describes
`IdentityProvider` as “the coordinator never reads identity fields,” while
the addendum coordinator correctly consumes trusted `actor.actor_id` for
server-derived idempotency scope and audit attribution (§6.1/§6.3). The
shorthand is wrong as a coordinator fact and must never be quoted as one.

**Proposed replacement wording** (recorded here as an **authorized future
source change**, to be applied under the recorded §2.1 implementation
grant and subject to the applicable phase gates; not applied by this
authorization record or this task):

> “Trusted identity boundary. The coordinator does not authenticate
> callers and does not derive identity from client input; it consumes the
> trusted `ActorContext.actor_id` supplied by this provider solely for
> idempotency scoping and audit attribution. `ActorContext` is data, not
> authentication proof.”

## 5. Phased plan, rollback, and migration (implementation authorized; phase gates apply)

- **Phase 0a — Request settlement (owner decisions recorded 2026-12-12;
  decision part of Phase 0):**
  all six owner choices are explicitly recorded in §3; no decision is
  inferred from silence. Choice 6's accepted Python support floor satisfies
  the owner-decision prerequisite for implementation consideration. The
  owner-decision recording work is complete; the owner-decision recording
  alone did not authorize implementation, and the separate explicit
  implementation grant is now recorded in §9 item 7 and the final
  authorization block below. The §7 editorial
  annotations have been published in this docs-only review branch. The §8
  acceptance list remains a future verification scope, not evidence of
  executed tests. Production deployment and migration remain separately
  gated: Choice 4's retention, encryption/access, RPO, and RTO values must
  be settled and the recovery sequence rehearsed before production migration;
  Choice 5's recorded posture does not itself authorize production deployment.
- **Phase 0b — Runtime-support alignment (implementation part of Phase 0;
  §2.1 item 1):** the first implementation work package, authorized under the recorded §2.1-only implementation grant in the final authorization block. Raise `pyproject.toml` to `requires-python >=3.13`;
  align CI to the decided floor and to each service image's actual runtime;
  update all four service Dockerfiles to per-service container Pythons
  chosen after per-service dependency/platform verification (including
  resolved CPU PyTorch for anomaly); make only the necessary per-service
  dependency-manifest, requirements, constraint, and lockfile changes
  needed to support the selected runtimes (each justified by a
  demonstrated compatibility requirement; unrelated upgrades excluded;
  resolved versions verified through actual builds/tests); pin each base
  image by digest under the recorded owner-approved on-demand,
  owner-directed per-image re-pin policy (§3 Choice 6; approval dated
  2026-12-25), with that recorded owner approval cited for **initial
  compliance** (no digest, resolved version, or test result is asserted
  here, and this gate stays blocked until initial-compliance evidence
  exists and all required criteria pass); **ongoing compliance** is
  evidenced separately, only when a re-pin event becomes due or is
  triggered, or by an explicit record that no event is yet due; in CI,
  build all four service images, run appropriate compatibility/smoke
  tests **inside each built image**, and verify the actual Python
  runtime **inside each built image** (host-only tests do not satisfy
  this requirement); and record per-image runtime evidence — in-image
  test results and verified runtime version, each bound to the exact
  built service-image digest tested by CI, with the built
  service-image reference/digest stated separately from its
  digest-pinned base-image reference/digest — in the future artifact
  specified in §6 item 6
  (`review-artifacts/phase-0.28.2-phase-0b-runtime-evidence.md`,
  specified, not created, by this record). **Initial compliance**
  requires all four service images built from base-image references
  pinned by digest, policies documented and owner-approved, and
  initial images compliant. The one consistent
  initial-compliance re-pin requirement at the Phase 0b exit gate is:
  Any re-pin due by the Phase 0b exit gate must be completed.
  **Ongoing compliance** requires subsequent re-pin events to be
  evidenced when triggered or due, with an explicit record when no
  event is yet due. Missing initial-compliance evidence, a
  non-compliant initial image, or failure to meet the
  initial-compliance re-pin requirement above blocks Phase 0b. No
  digest, resolved version, or test
  result is asserted in advance. Gate: independent review (§8) with the
  §6 item 6 evidence artifact complete for initial compliance (the
  re-pin policy and owner approval are already recorded in §3 Choice 6)
  — the gate is the initial-compliance
  gate; ongoing re-pin evidence is required thereafter, when an event
  becomes due or is triggered, or as an explicit record that no event
  is yet due. **Phase 0 must pass in full — Phase 0a
  decisions recorded and Phase 0b gate green — before Phase 1 (migration
  foundations) starts.** If Phase 0b evidence is incomplete or a gate
  fails, Phase 1 does not begin.
- **Phase 1 — Migration foundations:** §7.6 helpers + §3.8 runner +
  §7.5 helpers, with focused tests (items 1–11, 65–92, 106–116). Gate:
  independent review; Choice 2 acceptance evidence: in-image SQLite
  runtime diagnostics, simulated-shape capability/fallback tests, and
  bounded StoreError handling for missing or malformed results from every
  scalar probe. Simulated shapes do not prove execution on an older SQLite
  runtime.
- **Phase 2 — Persistence:** §§4–5 DDL + write/read paths, snapshot
  envelope, proposal canonical-body rule, audit projections/triggers
  (items 12–30, 42–46, 62–64). Gate: independent review.
- **Phase 3 — Coordinator (internal-only):** §6 flow incl. replay binding,
  blocked path, busy classification (items 31–61, 90–105, 117–143).
  Gate: independent review + full §8 suite green.
- **Phase 4 — (only if Choice 1-B selected, after its trust-mechanism
  prerequisite)** producer/`test_identity`/production-expiry safeguards
  with their own design review and tests (Choice 3 deferred list). Under
  Choice 1-A Phase 4 is **deferred entire** to the future
  identity-enablement milestone; production creation stays disabled. (The
  in-phase Choice 3 hardening — injected clock, no security `assert` —
  lands in Phase 3 under either option.)

**Rollback/migration plan.**
- All migration DDL and both `user_version` stamps occur in one
  `BEGIN IMMEDIATE` transaction; any failure rolls back DDL *and* version
  atomically — no manual version reset, no DDL retry inside a partial
  transaction, bounded 5-second busy policy (§3.8/§7.3).
- Verification (exact shape, capability-probed FK gate returning zero
  violations, `user_version == 2`) completes *inside* the transaction
  before COMMIT; a busy COMMIT leaves the transaction active and is rolled
  back under the §7.4 classifier — never reported as success.
- Capability/JSON probes run before DDL where possible, so an incapable
  runtime aborts before mutation.
- **No downgrade path is designed or claimed.** Reverting application code
  against a v2 database is untested behavior, not a rollback plan. Recovery
  therefore rests on a verified pre-migration backup.
- **Backup under maintenance mode (required sequence):** Python
  `sqlite3.Connection.backup()` — the online backup API, available since
  Python 3.7 — creates a consistent single-file snapshot of the database
  as of the backup, **but it does not itself freeze later writes**. The
  migration procedure must therefore: (1) enter maintenance mode — stop
  accepting new writes and **drain active writers** before backup;
  (2) create the backup **outside the source volume**; (3) verify it
  (integrity check, exact schema/`user_version` inventory, required data
  inventory); (4) **keep writes blocked through migration, verification,
  and successful commit** — writes resume only after the migration has
  verifiably committed, so no write can land against a half-migrated or
  rolled-back schema. `VACUUM INTO` is an optional alternative **only
  when SQLite ≥ 3.27.0 is attested** inside the built image (§3, Choice 2);
  it must not be assumed on unattested runtimes. If the migration fails
  and rolls back, recovery is the verified backup plus rehearsed restore —
  **no automatic downgrade path is implied**.
- **Backup/migration failure branches (fail-closed):** the maintenance/
  write gate is enforced by the **application/service composition**, not
  operator discipline alone; direct external database writers are outside
  the supported operational model. Backup must be **complete and closed**
  before verification begins. *Backup creation, completion, or verification
  failure* ⇒ do not begin migration; leave writes blocked; preserve the
  source DB; validate source state before any write release — if source
  state cannot be proven safe, remain in maintenance mode and require
  operator escalation. *Migration failure* ⇒ confirm rollback, re-validate
  the original schema/`user_version`/data state, and release writes only if
  the original state is proven usable; if rollback/state is uncertain, keep
  writes blocked and use the separately rehearsed restore procedure.
- **Backup verification & rehearsal (required, preserved):** verify the copy
  before use (integrity check, exact schema/`user_version` inventory, key
  data inventory); store it **outside the source volume**; and **rehearse
  restore + migration on a scratch copy before any production migration**.
  An unrehearsed restore is not a recovery plan.
- **Restore:** stop the service, replace the database file (and remove any
  stale `-wal`/`-shm`), start, and verify migration state — the rehearsal
  is what proves this sequence.
- **Retention, encryption/access, RPO/RTO: owner decisions** (§3 Choice 4;
  §9 item 4), not evidenced anywhere in the repository today (the Phase
  0.24 record states plainly: “no backup/retention policy”). Each value
  must be settled and recorded **before any production migration**.
  The recovery sequence itself was confirmed under Owner Choice 4 on
  2026-12-12; the four operational policy values remain unresolved.
- Idempotency/audit rollback: audit failure inside the creation transaction
  rolls back the whole creation (item 39); blocked events are written only
  in a separate transaction after confirmed rollback (items 53–61, 96–101).

## 6. Acceptance criteria (future tests — NOT RUN)

The implementation grant recorded in §9 item 7 authorizes work within
§2.1 and is subject to the implementation demonstrating the following
before the applicable phase exits and merges. Item 6 (Choice 6 / §2.1
item 1) is the Phase 0b exit gate: Phase 0 must pass (item 6 evidence
complete) before Phase 1 starts (§5).

1. **§8 items 1–143 executed and passing**, grouped: migration (1–11,
   65–78), snapshot hashes/envelope (12–18, 122–129), DDL/audit
   (19–30, 62–64), idempotency core (31–41, 47–52), trusted scope
   (49–52), blocked path (53–61, 96–101), coordinator SQLite error-handling
   coverage (140–143), replay scope/payload bindings
   (90–95, 102–105, 112–121), compatibility/fallbacks (79–92, 106–116),
   stage-D identity binding incl. A7a-1…3 / A7b / A7c / A8a / A8b /
   A8c-1…5 split-by-boundary cases and A9/A10 positive paths (130–139).
2. **Choice 2 evidence:** future CI executes diagnostics **inside the built
   incident-manager image**, recording Python version,
   `sqlite3.sqlite_version`, `sqlite3.sqlite_version_info`, and the tested
   image identity/digest (runner-only diagnostics are insufficient);
   simulated PRAGMA-shape tests for fallback paths (no claim that 3.7.15
   or any deployed version was executed unless in-image diagnostics prove
   it); **every** scalar probe (`foreign_keys`, `json_valid`, initial and
   post-migration `user_version`, fallback FK `COUNT(*)`) raises bounded
   `StoreError` on no-row/malformed results — pre-DDL probes **before** any
   transaction opens or DDL runs, in-transaction probes with full rollback.
   Simulated shapes are not claimed as old-runtime execution.
3. **Choice 3 tests (split by trust boundary):** *in-phase (either Choice 1
   option):* unavailable/untrusted/failing injected clock and scope
   mismatch fail closed with **zero persisted mutation** (inventory:
   `source_snapshots`, `operation_proposals`, `request_idempotency`,
   `execution_audit_events`, attempted-insert `sqlite_sequence`); no
   security-relevant `assert` in the coordinator path (`-O` included).
   *Deferred under Choice 1-A (not 0.28.2 acceptance):* production
   `test_identity` rejection, required-expiry enforcement, production
   trusted-clock wiring. **Plus, under Choice 1-A:** the automated
   production-reachable-surface test — attempts through every entry point
   the actual production composition exposes, asserting no
   proposal/snapshot/idempotency/audit mutation (DB/WAL byte identity not
   asserted), until the separate identity-enablement milestone. Direct
   in-process calls by already-trusted code are outside the external-caller
   threat model and are not claimed to be rejected.
4. **Non-goal assertions:** no new routes, empty executable registry,
   existing routes unchanged (§8 non-goal note), raw key absent from
   persistence/logs/audit/errors (item 52).
5. Full existing test suite at the implementation base remains green;
   exact commands and results reported — no claim of execution without
   output (this authorization record itself runs nothing).
6. **Choice 6 evidence — Phase 0b exit gate (project-wide, all four
   service images; §2.1 item 1):** the implementation must demonstrate
   all of the following. The `pyproject.toml` support floor is raised to
   `requires-python >=3.13`. CI is aligned to that decided floor, executes
   on that floor, and builds **each** service image
   (`incident_service`, `anomaly_service`, `payment_service`,
   `base_service`). For **each built image**, CI must run appropriate
   compatibility/smoke tests **inside that built image** and verify the
   actual Python runtime **inside that built image**. Host-only tests
   do not satisfy this requirement: testing only on the CI runner/host
   Python, without executing inside the built image, is insufficient
   for this gate for any of the four images. All four service
   Dockerfiles are updated to the chosen per-service container Python.
   Only the necessary per-service dependency-manifest, requirements,
   constraint, and lockfile changes needed to support the selected
   runtimes are made: each change is justified by a demonstrated
   compatibility requirement, unrelated dependency upgrades are
   excluded, and the resolved dependency versions are verified through
   actual image builds and the in-image tests above. For each built
   service image, the recorded runtime evidence binds the in-image
   test results and the verified actual Python runtime version to the
   exact built service-image digest tested by CI, and states that
   built service image's reference/digest separately from its
   digest-pinned base-image reference/digest (incident-image SQLite
   diagnostics per item 2 remain incident-specific; no digest,
   version, or result is asserted by this record — those are future
   implementation evidence).
   **Evidence artifact (future; specified here, not created by this
   record):** `review-artifacts/phase-0.28.2-phase-0b-runtime-evidence.md`
   must contain four identifiable image records, one per service image,
   each covering: (1) the built service-image reference and digest —
   the exact built service-image digest tested by CI — stated
   separately from the base-image reference and digest;
   (2) selected Python runtime; (3) the recorded re-pin policy and its
   effective date; (4) the recorded explicit owner approval, with
   approver identity `gm-prog` and decision date 2026-12-25 (recorded
   in §3 Choice 6; the artifact cites it);
   (5) in-image compatibility/smoke test results for that built image,
   bound to the exact built service-image digest in (1) tested by CI;
   (6) the verified actual Python runtime version inside that built
   image, likewise bound to that exact built service-image digest; and
   (7) build, compatibility, and re-pin evidence references.
   Implementation-evidence fields not yet resolved are left blank or
   marked PENDING; missing required initial-compliance evidence blocks
   Phase 0b. The re-pin policy owner approval is already recorded (§3
   Choice 6) and is not a pending approval item.
   **Re-pin compliance — initial vs ongoing:** *initial* Phase 0b
   compliance requires, for all four service images, base-image
   references pinned by digest, documented and owner-approved re-pin
   policies with effective dates recorded, and compliant initial
   images. The approved re-pin policy governs that base-image digest;
   the resulting built service image has its own digest, recorded as
   the exact built service-image digest tested by CI, to which the
   in-image test results and verified Python runtime remain bound.
   The one consistent initial-compliance re-pin requirement at the
   Phase 0b exit gate is:
   Any re-pin due by the Phase 0b exit gate must be completed.
   *Ongoing* compliance requires each subsequent re-pin event to be
   evidenced in the artifact when its policy trigger occurs or falls
   due, together with an explicit per-image entry recording when no
   re-pin event is yet due. Missing initial-compliance evidence, a
   non-compliant initial image, or failure to meet the
   initial-compliance re-pin requirement above blocks Phase 0b; the
   owner-directed re-pin policy and its dated approval are recorded in
   §3 Choice 6 (approval dated 2026-12-25; no digest, resolved version,
   or test result is asserted here), and the Phase 0b exit gate stays
   blocked until the required initial-compliance evidence exists and
   all §6 item 6 acceptance criteria pass; implementation itself is
   authorized by the grant recorded in §9 item 7 and the final
   authorization block.
   Per-service dependency/platform compatibility, including the resolved
   CPU PyTorch dependency for anomaly, is verified for each chosen
   container Python. No EOL interpreter (3.10) is used in any image/CI job
   unless a time-bounded Choice 6 risk record is on file. Items 1–5 above
   do not substitute for this gate: Phase 1 must not start until this item
   passes in full (§5 Phase 0b).

## 7. Documentation hygiene items (F2/F4) recorded by this authorization record

- The “all four owner decisions remain UNAPPROVED” preservation statements
  in the addendum’s round-history subsections (§3.11–§3.16) are
  **historical round-preservation statements**, superseded for current
  status by the Owner Decision Register (document head) and §9.3 “Gate”.
  They are preserved as history and must be read as such; no current-status
  meaning attaches to them.
- Addendum §10 ticks are **static/design review outcomes**, not executed
  tests; §11 is an unchecked pre-publication template. The only test
  contract is §8 (NOT RUN). Any stale publication-scope wording in §10 is
  labelled there as a historical/superseded snapshot and must not be relied
  on at current HEAD.
- The six owner choices in §3 of this record were explicitly recorded by
  the 2026-12-12 Owner Decision Session (see the dated session record in
  §3). The genuinely still-UNAPPROVED decision in the addendum remains
  only the separate project-wide SQLite minimum version (§7.6.5) —
  Choice 2 was recorded as **defer; none adopted**, so no project-wide
  SQLite minimum version exists. This is distinct from the six recorded
  choices, including Choice 6’s accepted Python floor, which creates no
  ARES project-wide SQLite minimum version (CPython’s SQLite build
  requirement is not an ARES minimum-version policy).

## 8. Independent review and CI gates (mandatory for authorized implementation)

1. Each phase (§5) merged only after independent review against the addendum
   section it implements; reviewer checks pinned-line citations anew rather
   than trusting this authorization record. Phase 0b (runtime-support alignment) must
   pass its §6 item 6 gate and independent review before Phase 1 starts
   or merges — Phase 0 must pass before Phase 1.
2. CI must execute the §8-derived suite (Choice 2 runtime evidence included)
   and the Phase 0b CI/image evidence (§6 item 6: floor alignment, builds
   of all four service images, appropriate compatibility/smoke tests run
   **inside each built image**, verification of the actual Python runtime
   **inside each built image** — host-only tests do not satisfy this
   requirement — and, in the future evidence artifact specified there,
   per-image in-image test results and verified runtime version, each
   bound to the exact built service-image digest tested by CI, with
   the built service-image reference/digest stated separately from
   its base-image reference/digest, plus the recorded owner-approved
   re-pin cadence/trigger policy for each image) on the implementation
   branch;
   failures block promotion. The owner-approved re-pin policy and its
   approval dated 2026-12-25 are recorded in §3 Choice 6; missing or
   non-compliant initial-compliance evidence, or failure to meet the
   initial-compliance re-pin requirement, blocks the Phase 0b exit
   gate. That requirement is:
   Any re-pin due by the Phase 0b exit gate must be completed.
   After initial compliance,
   each triggered or due re-pin — or an explicit “no event yet due”
   entry — must be evidenced in that artifact (§6 item 6).
3. Implementation pull requests merge to `main` only after satisfying the
   applicable CI, independent-review, and phase-exit gates. This
   authorization record contains the explicit §2.1 implementation grant
   in §9 item 7 and the final authorization block; that grant authorizes
   implementation work within §2.1 but does not waive any recorded gate
   or automatically authorize any merge. Scope expansion and production
   activities remain separately gated (§8 item 5; §9 item 8).
4. Security-sensitive diffs (coordinator trust boundary, §7.6 detection,
   audit writers) require review evidence recorded in the PR/report.
   Phase 0b runtime diffs (`pyproject.toml`, CI, Dockerfiles, and the
   per-service dependency manifests, requirements, constraints, and
   lockfiles listed in §2.1 item 1) require the same recorded review
   evidence for the §6 item 6 gate — in the future evidence artifact
   specified there — including the demonstrated compatibility
   justification for each dependency change.
5. Any scope expansion beyond §2.1 (endpoint, IdP, lifecycle, GC,
   project-wide SQLite minimum version, or runtime/CI/container changes
   beyond the Phase 0 package in §2.1 item 1) stops work and returns for
   separate design + authorization. (The accepted Python floor remains
   `>=3.13` per Choice 6; the project-wide SQLite minimum version remains
   deferred/UNAPPROVED per Choice 2 — §9 items 2 and 6.)

## 9. Recorded owner decisions, implementation grant, and production gates

1. **Choice 1 (F1/OD-2) - Option A recorded (2026-12-12):** production
   privileged proposal creation remains disabled throughout Phase 0.28.2.
   Production identity enablement is deferred to a separate, independently
   designed and authorized identity-enablement milestone.

2. **Choice 2 (F3/SQLite) - Defer recorded:** no project-wide SQLite
   minimum version is adopted. The project-wide SQLite minimum version
   remains **UNAPPROVED**. Positive capability
   detection, compatibility fallbacks, and fail-closed behavior remain
   required; simulated-shape tests are not old-runtime execution proof.

3. **Choice 3 (F5) - Accept as binding, split by trust boundary, recorded:**
   in-phase requirements include injected `ExecutionClock`, no
   security-relevant `assert`, and zero-mutation clock/scope failure tests.
   The production producer, production `test_identity` rejection, actor
   expiry enforcement, and production trusted-clock wiring remain deferred
   under Choice 1-A to the separate identity-enablement milestone.

4. **Choice 4 (backup/recovery) - Confirmed as-is (2026-12-12):** the
   maintenance-mode sequence is binding: drain writers, create and verify a
   backup outside the source volume, keep writes blocked through migration,
   verification, and commit, rehearse restore and migration on a scratch
   copy, and provide no automatic downgrade. Retention, encryption/access
   control, RPO, and RTO remain unset and must be recorded before any
   production migration. The production-migration gate remains closed.

5. **Choice 5 (deployment posture) - Confirmed (2026-12-12):** one active
   incident-manager instance, with SQLite on local persistent storage on
   the same host. Shared/network filesystems and multi-host direct database
   access remain prohibited. Single-instance is an ARES conservative policy,
   not a SQLite mandate; relaxation requires separate coordination design,
   concurrency tests, and architecture review. This decision does not grant
   production-deployment authorization.

6. **Choice 6 (Python runtime) - Accepted (2026-12-12):** the project-wide
   support floor is `requires-python >=3.13`, with CI coverage for the
   selected floor and all four service-image runtimes, in-image Python
   runtime reporting, per-service dependency/platform verification
   (including resolved CPU PyTorch), evidence-based evaluation of 3.14/3.15,
   and per-image digest pinning with a controlled re-pin cadence. This is a
   support-policy decision only; no runtime, source, CI, or container change
   has been implemented or authorized **by it**. Implementation of that
   policy is scoped as the Phase 0 runtime-support alignment work package
   (§2.1 item 1; §5 Phase 0b) and is authorized by the explicit
   implementation grant recorded in item 7 below — Phase 0 must pass
   (§6 item 6) before Phase 1 starts. **Image re-pin policy recorded
   2026-12-25:** the owner-directed on-demand per-image re-pin policy and
   its dated approval (approver identity `gm-prog`) are recorded
   in §3 Choice 6. That policy approval is distinct from the separate
   implementation grant, which is now recorded in §9 item 7 and the
   final authorization block. The Phase 0b exit gate remains blocked
   (§6 item 6) until initial-compliance evidence exists and all acceptance
   criteria pass; the implementation grant permits work but does not
   itself satisfy the exit gate. Evidence that the policy is
   followed is an **ongoing-compliance** matter, required only when a
   re-pin event becomes due or is triggered, or as an explicit record
   that no event is yet due. Phase 0b evidence covers **initial
   compliance** (all four service images built from base-image
   references pinned by digest, documented owner-approved policies,
   compliant initial images, and the re-pin
   requirement for the exit gate met) and thereafter **ongoing
   compliance** (re-pin evidence when events become due or are
   triggered, or an explicit record that no event is yet due). The one
   consistent initial-compliance re-pin
   requirement at the Phase 0b exit gate is:
   Any re-pin due by the Phase 0b exit gate must be completed.
   That evidence also includes,
   for each of the four built images, CI having built the image, run
   appropriate compatibility/smoke tests inside the built image, and
   verified the actual Python runtime inside the built image — host-only
   tests do not satisfy this requirement — with in-image test results
   and verified runtime version, each bound to the exact built
   service-image digest tested by CI (the built service-image
   reference/digest stated separately from the base-image
   reference/digest), recorded in the future artifact specified in
   §6 item 6
   (`review-artifacts/phase-0.28.2-phase-0b-runtime-evidence.md`,
   specified, not created, by this record), with
   implementation-evidence fields not yet resolved left blank or marked
   PENDING; missing required initial-compliance evidence blocks the
   Phase 0b exit gate. The re-pin policy and its owner approval (owner
   `gm-prog`, date 2026-12-25) are already recorded in §3 Choice 6. The
   CPython 3.13 SQLite build
   requirement is not an ARES project-wide SQLite minimum version.

7. **Implementation authorization granted 2026-12-25:** the owner
   explicitly grants Phase 0.28.2 implementation authorization under
   §2.1, including Phase 0b. Owner: `gm-prog`. Date: 2026-12-25.
   The grant covers §2.1 only and is subject to all recorded choices and
   safeguards. Work starts with Phase 0b runtime-support alignment.
   Phase 0b must pass the complete §6 item 6 acceptance gate and
   independent review before Phase 1 starts or merges (§5/§6/§8).
   This grant does not waive any required evidence, digest pinning,
   owner-approved re-pin policy, compatibility test, or independent
   review. It grants none of the separate production gates: production
   identity (Choice 1 / §9 item 1), backup and recovery prerequisites
   (Choice 4 / §9 item 4), deployment posture (Choice 5 / §9 item 5),
   or production deployment and migration authorization (§9 item 8).
   Those remain separately gated and unauthorized.

8. **Production deployment and migration remain separately gated:** the
   confirmed Choice 5 posture does not grant deployment permission. Choice
   4's outstanding operational policy values and required recovery
   rehearsal must be completed before production migration, together with
   the separate production authorization. The production authorization
   block remains a distinct decision.


## 10. Official references (accessed 2026-12-12)

- Python lifecycle — 3.10 end-of-life 2026-10-01 (final release 3.10.22);
  3.11 security-only to 2027-10; 3.13–3.15 longer runways:
  <https://devguide.python.org/versions/>;
  <https://www.python.org/downloads/release/python-31022/>
- Python 3.13 `sqlite3` documentation — CPython 3.13 requires SQLite
  ≥ 3.15.2 to build the extension (a CPython fact, not an ARES minimum);
  `Connection.backup()` online-backup API (since Python 3.7):
  <https://docs.python.org/3.13/library/sqlite3.html>;
  <https://docs.python.org/3.13/library/sqlite3.html#sqlite3.Connection.backup>
- Historical: Python 3.10 `sqlite3` documentation — CPython 3.10 required
  SQLite ≥ 3.7.15 (the origin of the design's historical floor wording):
  <https://docs.python.org/3.10/library/sqlite3.html>
- PyTorch 2.15 release — supports Python 3.11–3.15, drops 3.10:
  <https://pytorch.org/blog/pytorch-2-15-release-blog/>
- SQLite WAL mode — same-host requirement, one writer at a time; WAL is
  not a network-filesystem or multi-host design:
  <https://www.sqlite.org/wal.html>
- SQLite appropriate uses — where SQLite fits and where it does not:
  <https://www.sqlite.org/whentouse.html>
- `VACUUM INTO` — added in SQLite 3.27.0:
  <https://sqlite.org/lang_vacuum.html>
- `PRAGMA foreign_keys` — enablement/verification behavior:
  <https://sqlite.org/pragma.html#pragma_foreign_keys>

**Implementation authorization granted** (scope: §2.1 only, as
conditioned by the marked choices; **valid only if Choices 1, 2, 3, 4, 5,
and 6 are each explicitly marked and decided in §3** — a grant with any
choice blank is not a grant — **and Choice 6 is not marked “Defer”**:
**Choice 6 Defer means implementation cannot be granted**, however the
checkbox below is marked. The pre-implementation Python decision gate is
satisfied **only** by one of: (a) an accepted supported floor, (b) an
evidence-backed supported alternative recorded in §3 Choice 6, or (c) an
explicitly recorded time-bounded EOL risk acceptance in §3 Choice 6):
**☑ Granted (Choices 1–6 as marked in §3) ☐ Deferred ☐ Declined.
Owner: `gm-prog` Date: 2026-12-25**

**Grant record: `Granted | Owner: gm-prog | Date: 2026-12-25 | Scope: §2.1 only`.**

*Prerequisites preserved by a grant above: Choice 1-B (if marked) still
requires its separately specified and reviewed non-IdP trust mechanism
before Phase 4 work; Choice 2 deferral (if marked) is a valid recorded
choice that creates no project-wide SQLite minimum version; Choice 6
(Python floor) must satisfy the gate above before implementation begins,
distinct from Choice 2 — a Choice 6 “Defer” marking makes any “Granted”
marking above invalid. The recorded grant above covers §2.1 including
the Phase 0 runtime-support alignment package (§2.1 item 1; §5 Phase 0b),
which must pass before Phase 1 starts — initial Phase 0b compliance (all four
service images built from base-image references pinned by digest,
policies owner-approved and recorded) evidenced
in the future artifact specified in §6 item 6, including, for each
built image, in-image compatibility/smoke test results and the
verified actual Python runtime version inside the built image, each
bound to the exact built service-image digest tested by CI, with
that built service-image reference/digest stated separately from
its base-image reference/digest (host-only tests do not satisfy
§6 item 6). The one
consistent initial-compliance re-pin requirement at the Phase 0b exit
gate is: Any re-pin due by the Phase 0b exit gate must be completed.
Ongoing compliance thereafter requires re-pins to be evidenced when
triggered or due or explicitly recorded as not yet due; the Choice 6
policy recording alone
granted none of the implementation, and no production identity,
deployment, or migration
is granted.*

**Production deployment / production migration (SEPARATE — an
implementation grant above does NOT grant this, and nothing here is
production permission):**

**Request status: ☐ Not requested / deferred ☐ Requested for review.**
“Requested” means *submitted for review only* — it is **never** permission
to deploy, migrate, run DDL, or change production state in any way.

*Prerequisites — every one must be satisfied before the owner-authorization
decision below may be completed:* Choice 4 confirmed, or an acceptable
recorded alternative with equivalent safeguards; **all four** policy values
(retention; encryption/access; RPO; RTO) settled and recorded; backup
created and verified per §5; restore + migration rehearsed on a scratch
copy; **and** Choice 5 posture confirmed — **or** its alternative
separately architecture-reviewed **and explicitly accepted by the owner in
a recorded decision** (architecture review alone is **not** owner approval).

**Owner authorization decision (separate; complete only after *all*
prerequisites above are satisfied): ☐ Granted ☐ Deferred ☐ Declined.
Owner: ____________ Date: ____________**

**Production activity remains prohibited until this separate approval is
explicitly recorded above.** Deferred Choice 4 values or an unreviewed /
unaccepted Choice 5 alternative keep this production gate **closed**.

*Implementation authorization is explicitly Granted under §2.1,
with Owner `gm-prog` and Date 2026-12-25, as recorded above.
Phase 0b is the first implementation package and must pass its full
acceptance and independent-review gates before Phase 1. Production
deployment and migration remain unauthorized pending their separate
authorization block and prerequisites. OD-1(A)–OD-4(A) stand as
recorded; existing-route and deployment security remain unverified.*
