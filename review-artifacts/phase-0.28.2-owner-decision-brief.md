# Phase 0.28.2 — Owner Decision Brief (OD-1 … OD-4)

**Status: OD-1 through OD-4 are OWNER-APPROVED — RECORDED (Option A each;
see Owner choice lines). Phase 0.28.2 implementation is NOT AUTHORIZED —
PENDING SEPARATE OWNER AUTHORIZATION.** Recording these four decisions does
not grant architecture approval beyond the decisions themselves and does not
authorize implementation. Each decision was made and recorded separately.

**Evidence baselines (pinned, read-only):**

- Product source: main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`.
- Architecture addendum: `review-artifacts/phase-0.28.2-architecture-decisions.md`
  (baseline `abb611042bccb89b12b532609b03eac1b41153f0`), Owner Decision Register
  lines 19–33 (now recording the same four owner selections; OD-1/OD-4
  explicitly separate, line 33).

**Reading guide.** Claims are tagged **[Verified]** (confirmed at the pinned
sources), **[Required future safeguard]** (design requirement with no
implementation at the pins), or **[Unresolved]** (owner/deployment choice still
open). Unverified deployment assumptions are stated plainly and never presented
as facts.

---

## OD-1 — Schema-version authority

**Exact question.** Shall `PRAGMA user_version` be the sole schema-version
authority (1 = validated Phase 0.27 baseline, 2 = Phase 0.28.2 schema), guarded
by exact schema-shape validation? (Whether a migration ledger exists is
decided separately under OD-4; neither decision implies the other.)

**Options.**

- (A) `user_version` sole authority + exact shape validation *(recommendation)*.
- (B) Migration-ledger table as the authority.
- (C) Hybrid — both stored; coherent only with an explicit precedence rule.

**Version-0 semantics [Verified].** `user_version = 0` means **unversioned**,
not necessarily empty. It is the value for a brand-new database and for any
pre-versioning legacy database — which is what today's code produces, since
`initialize()` runs `CREATE TABLE IF NOT EXISTS` statements and stamps no
version (`services/incident_service/store.py:341-350` at main `37e4dbd…`; no
`user_version` anywhere in `services/` at that pin). The design classifies a
`0` database by exact shape, inside the single migration transaction
(addendum §3.8 lines 491–519; §7.5 lines 2094–2120):

- **Truly empty** (no application tables, indexes, views, or triggers in
  `main.sqlite_master`, with defined treatment of SQLite-internal objects;
  ambiguous internal state fails closed): bootstrap the pinned baseline
  statements, validate the baseline shape, stamp `1` (lines 493–507).
- **Recognized populated Phase 0.27 schema** (whole schema exactly matches the
  pinned baseline inventory — tables, column order/types, CHECK/UNIQUE/FK
  definitions, indexes): validate, stamp `1`, then migrate to `2` in the same
  invocation (lines 501–515; §7.5 lines 2116–2120).
- **Partial/corrupt schema** (anything else): `StoreError` — “partial/corrupt
  unversioned database; cannot auto-upgrade” (line 503). No repair, no blind
  acceptance.

Because the second step is a separate `if current_version == 1` (not `elif`,
line 509), both empty and recognized-legacy databases reach v2 in **one
migration invocation**, atomically, with verification before COMMIT (lines
509–543). Preserved behaviours: an existing validated **v1** migrates to `2`;
an existing **v2** takes no migration branch and is validation-only (returns
2); any **unsupported version** (future `>2`, or any value other than 0/1/2)
fails closed (lines 517–519).

**Shape validation is not tamper protection [Verified].** Exact schema-shape
validation detects drift between the stamped version and the actual schema; it
does not protect against database-file tampering. `user_version` is a 4-byte
header integer (offset 60) that SQLite itself never uses, so anyone with
database write access can set it. File-integrity/anti-tamper controls are out
of scope for this decision and must not be inferred from options (A)–(C).

**Consequences.**

- *Security:* `user_version` is a routing signal, not integrity proof; shape
  validation is the guard. A ledger (option B/C) adds a second writable source
  of truth and its own tamper/bootstrap surface (see OD-4).
- *Operational:* stamp and DDL share one `BEGIN IMMEDIATE` transaction
  (the underlying primitives exist today at `store.py:288-320`); SQLite
  `BEGIN…COMMIT` transactions do not nest (savepoints are used instead), so
  the stamp-1 → migrate → stamp-2 sequence must run in a single transaction.
- *Compatibility:* OD-1 introduces no SQLite engine-version coupling.
  At pinned main `37e4dbd1cdcd7fe19ee2e4ab6f09b3789c01932a`, `pyproject.toml:10` still declares
  `requires-python = ">=3.10"`; this is the verified source-state
  baseline, not the current owner-approved Python support policy.
  The separate Choice 6 recorded in the implementation-authorization
  proposal on 2026-12-12 accepts `requires-python >=3.13` as policy only.
  That acceptance does not authorize changes to `pyproject.toml`,
  CI, Dockerfiles, or requirements.

**Evidence.** `store.py:49-127` (current four tables, no versioning),
`store.py:288-350`; addendum §3.8 lines 439–543, §7.5 lines 2094–2120 at
`abb6110…`. External: [SQLite PRAGMA `user_version`](https://www.sqlite.org/pragma.html#pragma_user_version);
[SQLite transactions](https://www.sqlite.org/lang_transaction.html).

**Owner choice — OD-1: OWNER-APPROVED — RECORDED (Option A).** `PRAGMA
user_version` is the sole schema-version authority, guarded by exact
schema-shape validation. Rationale: one authoritative source; avoid competing
state; fail closed on unsupported versions and partial, corrupt, or mismatched
schemas. Shape validation is not database-file tamper protection. This
decision decides only schema-version authority and does not determine OD-4;
OD-4 independently records no ledger (Option A), and neither decision implies
the other.

---

## OD-2 — Trusted actor identity

**Exact question.** Which actor-identity model shall Phase 0.28.2 adopt —
(A) trusted internal `ActorContext` only, with no production identity provider
*(recommendation)*; (B) client-supplied identity; or (C) a scope-expanding
production-IdP alternative requiring separate architecture/security design and
explicit owner authorization (choosing C does not authorize implementation)?
**OWNER-APPROVED — RECORDED (Option A).**

**Options.** (A) Trusted internal `ActorContext` only, no production IdP
*(recommendation)*. (B) Trust client-supplied identity. (C) Build a production
IdP now — a genuine, explicitly scope-expanding alternative. Choosing (C)
would require separate architecture/security design and explicit owner
authorization for that expanded scope; selecting (C) here does not itself
authorize implementation. Under the recommendation (A), no production IdP
implementation is included in this phase.

**Trust boundary.**

- **[Verified] `ActorContext` is data, not authentication proof.** It is “a
  trusted actor *record*” whose `authenticated=True` / `identity_source`
  fields are validated contract values, “not evidence that a trusted provider
  created the object”; Pydantic validation and `frozen=True` “do not
  authenticate a caller and cannot turn client-controlled JSON into trusted
  identity” (`services/incident_service/execution_contracts.py:524-531` at
  main `37e4dbd…`). Identity in this model is *claimed* and must be resolved
  through a trusted server-side provider; client JSON must never be treated as
  authenticated (`execution_contracts.py:14-16`).
- **[Verified] Coordinator role.** The coordinator does not authenticate
  callers and does not derive identity from client input, but it **does
  consume trusted `ActorContext.actor_id`** for server-derived idempotency
  scope and audit attribution: addendum §6.1 derives the scope exclusively
  from `ActorContext.actor_id`, a server-owned operation constant, and a
  server-resolved incident id (addendum lines 1431–1436; pseudocode
  `actor_id=actor.actor_id`, lines 1478–1484). Actor attribution is mandatory
  on every path, with fail-closed behaviour and no synthesized fallback actor
  if a trusted context is unavailable (line 1439; lines 1475–1476). The scope
  contract itself carries `actor_id`
  (`execution_contracts.py:1821-1826`).
- **[Verified] `IdentityProvider` and `ExecutionClock` are Protocols, not
  production implementations.** The capabilities module is “contracts only”
  with no identity provider implemented
  (`services/incident_service/execution_capabilities.py:1-5`); `IdentityProvider`
  declares `resolve_actor() -> ActorContext | None`
  (`execution_capabilities.py:73-81`) and `ExecutionClock.now_utc()` is
  documented as “the authoritative UTC time for expiry and freshness
  decisions” (`execution_capabilities.py:62-67`). Phase 0.28.1 “contains no
  `IdentityProvider` implementation” (`execution_contracts.py:537-539`). The
  only implementation-shaped objects at pinned main are test doubles:
  `DummyIdentityProvider.resolve_actor()` returns `None` and `DummyClock`
  (`services/incident_service/test_execution_capabilities.py:30-35, 62-67`).
  **Only a trusted server-side producer may supply production `ActorContext`
  values**, constructed after its own authentication/authorization checks
  (`execution_contracts.py:533-536`); client JSON must never create a
  privileged context. **If no trusted producer is available, privileged
  proposal creation fails closed.**
- **[Verified] + [Required future safeguard] `test_identity` is test-only.**
  `test_identity` is one of three `ActorType` literals
  (`execution_contracts.py:174`), permitted only via a test-only provider “in
  an isolated harness” (`execution_contracts.py:538-539`). No production guard
  rejecting test identities exists in the inspected source. **Required
  safeguard:** production composition must reject `test_identity` contexts
  before coordinator use. This is a required future safeguard, not an
  implemented feature.
- **[Verified] + [Required future safeguard] Expiry.** Today the model only
  checks window ordering when expiry is present (`expires_at` defaults to
  `None`, `execution_contracts.py:553`; validator lines 555–559); no
  production clock is wired. **Required future safeguard under OD-2(A)
  (not implemented; not implementation authorization):** privileged use
  requires `expires_at` to be present and later than trusted
  `ExecutionClock.now_utc()`. Missing expiry, an expired context, or an
  unavailable/untrusted clock fails closed before privileged use.

**Consequences.**

- *Security:* trust is exactly as strong as the trusted producer boundary;
  option (B) lets any caller impersonate any actor and defeat actor-scoped
  idempotency and audit attribution. Option (C) is the real fix but is a
  substantial scope expansion requiring separate design and explicit owner
  authorization; choosing it here does not authorize implementation.
- *Operational:* under recommendation (A) only, no login/token machinery
  ships in this phase; option (C) is a scope expansion that would require
  separate design and explicit authorization before any implementation.
  “Trusted internal” must never be read as “the current API authenticates
  callers” (see OD-3).
- *Compatibility:* contract shapes already exist at baseline; nothing changes
  externally.

**Evidence.** `execution_contracts.py:14-16, 174, 524-559, 1821-1826`;
`execution_capabilities.py:1-5, 62-81`;
`test_execution_capabilities.py:30-35, 62-67`; addendum at `abb6110…` lines
25, 1431–1439, 1464–1484. External: [OWASP Authorization Cheat
Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Authorization_Cheat_Sheet.html)
(server-side enforcement, never client-side); [NIST SP
800-63C](https://pages.nist.gov/800-63-4/sp800-63c.html) (access only after
verifying a signed, audience-bound IdP assertion server-side — proof verified
server-side, not asserted by the client).

**Owner choice — OD-2: OWNER-APPROVED — RECORDED (Option A).** Trusted,
server-side internal `ActorContext` only; no production identity-provider
implementation in this phase. **B rejected; C not selected.** Client identity
is never trusted; `ActorContext` is data, not authentication proof; the
coordinator may consume `actor.actor_id` for idempotency scoping and audit
attribution but must not authenticate callers or derive trusted identity from
client input; missing trusted context fails closed. Still unresolved and
unimplemented: the production context producer, production rejection of
`test_identity`, and trusted `ExecutionClock` wiring/expiry enforcement.
Option C would require separate architecture/security design and explicit
authorization.

---

## OD-3 — No public proposal-creation endpoint

**Exact question.** Shall Phase 0.28.2 add no public HTTP proposal-creation
endpoint, keeping proposal creation internal-only? **OWNER-APPROVED —
RECORDED (Option A).**

**Options.** (A) Internal-only, no new route *(recommendation)*. (B) Public
endpoint now.

**Consequences of internal-only.** Proposal creation is then reachable only by
trusted in-process coordinator code and test harnesses; no external caller can
create proposals, and the idempotency/audit flow is exercisable only
internally. The deferred endpoint work (authentication, transport validation,
abuse controls) is avoided rather than retrofitted, and properly depends on
OD-2's unresolved trusted-context producer, production `test_identity`
rejection, and trusted-clock/expiry safeguards, which require separate design
and implementation authorization (OD-2 itself is approved; those safeguards
remain unimplemented).

**This does not secure existing HTTP routes [Verified].** OD-3 prevents adding
a sensitive surface; it does not protect the existing API. At pinned main
`37e4dbd…`, `services/incident_service/main.py` has **13 route decorators**
(lines 328–1139) and **11 `Depends(get_store)` occurrences** (lines
329–1149) — not every route uses `get_store`, and `get_store` is not
authentication: it only returns the process-wide store
(`main.py:226-232`). No authentication middleware and no authentication
dependency were found (no `add_middleware`, no authentication/security
dependency); the app is constructed plainly (`main.py:250`), and the code
itself calls the telemetry endpoint “unauthenticated” (lines 111–114). No
proposal route exists in the route inventory (`main.py:328-1155`). Proposal
contracts exist without HTTP binding (`execution_contracts.py:748-771`).

**[Unresolved / unverified]** Deployment-level controls (reverse proxy,
network policy, mTLS) are **unverified** — nothing in the repository evidences
them. They must not be assumed when answering OD-3.

**Evidence.** `main.py:111-114, 226, 250, 328-1155` at main `37e4dbd…`;
addendum line 27.

**Owner choice — OD-3: OWNER-APPROVED — RECORDED (Option A).** Proposal
creation remains internal-only; no public HTTP proposal-creation endpoint.
**B rejected.** Rationale: do not expose proposal creation externally before
the required authentication, authorization, transport-validation, and
abuse-control foundations are separately designed and authorized. Any future
endpoint requires separate security/architecture design, including OD-2's
unresolved trusted-context producer, production `test_identity` rejection,
and trusted-clock/expiry safeguards, and explicit authorization. This
decision does not secure, modify, or certify existing routes; deployment-level
controls remain unverified.

---

## OD-4 — No separate migration-ledger table

**Exact question.** Shall Phase 0.28.2 not add a separate migration-ledger
table? **OWNER-APPROVED — RECORDED (Option A).** OD-4 is separately answerable from OD-1: OD-1 asks what
is authoritative; OD-4 asks whether the table exists. Approving one never
implies the other (addendum line 33).

**Options.** (A) No ledger *(recommendation; the recommended pairing with
OD-1(A))*. (B) Ledger table added, in one of two distinct roles that must not
be conflated: (B-authoritative) an authoritative migration ledger, or
(B-audit-only) a non-authoritative audit-only ledger.

**Consequences.** An *authoritative* ledger is a second source of truth
requiring bootstrap rules (creating the table that records its own creation),
integrity rules, atomicity rules, and reconciliation/precedence rules against
`user_version` and actual schema shape. A *non-authoritative audit-only*
ledger is different in kind: if `user_version` remains the sole authority
(OD-1(A)), an audit-only ledger **cannot override migration decisions** — it
cannot authorize, redirect, or veto a migration, which is governed solely by
`user_version` plus exact schema shape. Because no competing authority exists
in that pairing, no competing-authority precedence rule is required; instead
the audit-only variant must define (i) that non-authority explicitly, (ii)
consistency mechanics for when/how audit rows are written relative to a
migration, and (iii) discrepancy treatment: any discrepancy between the
audit-only ledger and `user_version`/schema is preserved and surfaced as an
audit-integrity finding for reconciliation, governs no migration decision,
and neither record is silently rewritten to force agreement. Either ledger
role's only offsetting benefit over (A) is an audit trail `user_version`
cannot provide — obtainable only if the role is defined as above. **A
competing-authority ledger or hybrid must define authority/precedence,
bootstrap, atomicity, and reconciliation before it is coherent; an audit-only
ledger must instead define non-authority, consistency, and discrepancy
treatment.** At pinned main no ledger exists (`store.py:49-127` declares the
only four tables).

**Evidence.** `store.py:49-127` at main `37e4dbd…`; addendum lines 23, 29, 33
at `abb6110…`.

**Owner choice — OD-4: OWNER-APPROVED — RECORDED (Option A).** No separate
migration-ledger table. **B-authoritative and B-audit-only rejected.**
Rationale: keep schema-version management minimal and unambiguous;
`user_version` (OD-1(A)) remains the sole schema-version authority; avoid
additional migration-state persistence, bootstrap complexity, consistency
rules, and reconciliation requirements. Preserve transactional migrations,
exact schema-shape validation, and fail-closed handling; no migration
decision may depend on a ledger. This concerns migration-ledger persistence
only; it does not remove or redefine ARES operational audit events.

---

## OD-1 × OD-4 coherence matrix

| OD-1 authority | OD-4 ledger? | Coherence |
| --- | --- | --- |
| `user_version` sole (A) | No (A) | Coherent — **recommended pairing** |
| Ledger authoritative (B) | Yes, authoritative (B-authoritative) | Coherent, but needs full bootstrap/integrity/atomicity design plus an explicit precedence rule (competing authority) |
| Both stored (C) | Yes, authoritative (B-authoritative) | Coherent **only** with an explicit precedence rule: which wins on disagreement, plus bootstrap and atomicity rules |
| `user_version` sole (A) | Yes, audit-only (B-audit-only) | Coherent without any competing-authority precedence rule, provided non-authority is explicit: the ledger cannot override migration decisions, and consistency plus discrepancy/reconciliation treatment are defined |

Competing-authority ledger/hybrid combinations without an explicit
authority/precedence rule are incomplete, however OD-1 and OD-4 are
individually answered. Audit-only pairings need the different completeness
condition in the last row — non-authority and discrepancy treatment — not a
precedence rule, because no competing authority exists in that pairing.
**Recorded pairing: OD-1(A) + OD-4(A) — no ledger and no competing authority,
so no competing-authority precedence rule is needed.**

---

## Unresolved deployment questions

1. **OD-2 producer mechanism [Unresolved].** Which trusted component
   constructs production `ActorContext` values in a deployment, and how does
   it authenticate/authorize before construction? No producer is invented by
   this brief; where trust cannot be established, behaviour is fail-closed.
2. **`test_identity` exclusion mechanism [Unresolved].** By what mechanism
   does production composition reject test identities before coordinator use?
   (Required safeguard; not implemented.)
3. **Trusted-clock wiring [Unresolved].** What is the production
   `ExecutionClock` source, and how is it wired? (Required for the expiry
   recommendation; not implemented.) The expiry *policy* itself is resolved
   as a recommendation — present and later than trusted `now_utc()`, else
   fail closed — recorded as a required future safeguard under OD-2(A),
   still unimplemented.
4. **OD-1/OD-4 authority and reconciliation [Resolved by the recorded
   pairings].** OD-1(A) + OD-4(A) are recorded: no ledger, no competing
   authority, and therefore no competing-authority precedence, bootstrap,
   atomicity, or reconciliation rule is needed. (For completeness: the
   rejected competing-authority variants would have required a precedence
   rule, and a rejected audit-only variant would have required defined
   consistency/discrepancy treatment instead.)
5. **OD-3 sequencing and existing-route exposure [Unresolved/unverified].**
   Is a future proposal endpoint gated on a production-IdP decision, and are
   deployment-level controls for today's unauthenticated routes in scope
   anywhere? Deployment-level controls are unverified in the repository.

## Verified / required-future / unresolved — summary

- **Verified facts:** pinned-main behaviour cited per decision (unversioned
  `initialize()`, protocol-only identity/clock capabilities with test doubles
  only, unauthenticated in-source FastAPI surface, addendum coordinator
  consuming `actor.actor_id` with fail-closed attribution).
- **Required future safeguards (design recommendations, not implemented, not
  authorized):** production rejection of `test_identity`; expiry
  present-and-future against a trusted clock with fail-closed defaults.
- **Unresolved choices:** producer construction mechanism, test-identity
  exclusion mechanism, clock wiring, future endpoint sequencing and
  deployment-level controls. (OD-1/OD-4 authority is resolved by the recorded
  OD-1(A) + OD-4(A) pairing: sole `user_version` authority, no ledger, no
  competing-authority precedence rule.)

**OD-1 through OD-4 are OWNER-APPROVED — RECORDED (Option A each), as
recorded at each Owner choice above. Phase 0.28.2 implementation is NOT
AUTHORIZED — PENDING SEPARATE OWNER AUTHORIZATION.** Recording these
decisions does not authorize implementation, and the unresolved safeguards
above remain unimplemented.
