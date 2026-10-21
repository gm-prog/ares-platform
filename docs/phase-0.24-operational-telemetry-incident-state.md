# Phase 0.24 — Operational Telemetry & Incident State

Status: implemented and locally validated (Phase 0.24).
Scope: a small operational layer that records what a system reports (telemetry
observations and alerts) and holds incident state in a local SQLite database.

> **Status boundary.** Nothing in this phase is autonomous. Alerts are external
> input submitted by a client; the incident service does not detect anomalies,
> does not read detector status, does not infer alerts from configuration, and
> performs no remediation action of any kind. This phase does **not** enable,
> promote, or serve detector weights: `POST /api/v1/detect` keeps returning
> `503 detector_not_ready`. SQLite is a local prototype store for a single
> host; this is not a production certification, not a durable distributed
> system, and not a high-availability design.

## 1. Purpose and scope

Phase 0.23 answered a scientific question about detector quality. Phase 0.24
answers an operational one: *can the platform record operational state and keep
an incident history about it, usefully, before any detector is ready?*

The phase adds one service, `services/incident_service/`, that provides:

- deterministic ingestion of **operational telemetry observations**
  (`POST /api/v1/telemetry/observations`) with strict validation;
- bounded, filterable reads of stored observations;
- **alert ingestion** (`POST /api/v1/alerts`) as the single, explicit source of
  incident creation;
- **incident state** with an explicit lifecycle
  (`OPEN → INVESTIGATING → RESOLVED`, `INVESTIGATING → ESCALATED`,
  `ESCALATED → RESOLVED`) and an append-only event history;
- a bounded operational projection published by the existing local collector
  when an explicit target is supplied;
- a Compose service (`incident-manager`, container `ares-incident-manager`,
  port `8003`) with a persistent volume for the SQLite file.

In scope: ingestion, validation, storage, lifecycle enforcement, idempotency,
auditability, bounded queries, health, minimal counters, and the collector
projection. Nothing else.

## 2. Non-goals

Deliberately absent, and not to be added speculatively by this phase:

- no LLM, RAG, FAISS, embedding store, GAT, PPO, new ML model, retraining,
  promotion, serving, or auto-loading of any artifact;
- no handling, remediation, rollback, or execution of anything: no `kubectl`,
  Terraform, Docker, Git or PR automation, no Kubernetes controller, no runbook
  execution, and no command execution driven by alert content;
- no detector change: the frozen feature order, network architecture, threshold
  policy, artifact format, Phase 0.22 manifest semantics, and Phase 0.23
  methodology are untouched;
- no Prometheus stack, OpenTelemetry Collector, broker, Redis, Kafka, Postgres,
  multi-agent system, memory layer, or generic plugin/event-bus abstraction;
- no incident dashboard, React work, cloud deployment, authentication, or RBAC;
- no remediation semantics hidden behind an "escalate"/"resolve" name: a
  transition is a recorded state change, not an action.

## 3. Architecture and boundaries

```
payment_service (8002)          external alert source (client / monitor)
        │                                    │
        │ real HTTP traffic                  │ POST /api/v1/alerts
        ▼                                    ▼
scripts/collect_telemetry.py  ──►  incident_service (8003)
   (local JSONL record kept)         │  operational projection only
                                     ├─ telemetry_observations
                                     ├─ alerts
                                     ├─ incidents
                                     └─ incident_events (append-only)
```

- The incident service is **independently deployable**: it does not import,
  call, or wait for the anomaly service, has no shared database with it, and
  serves traffic whether or not the detector is ready (proved in §15 with the
  detector both returning `503` and being stopped entirely).
- The experimental pipelines (Phases 0.15–0.23) remain separate. Local JSONL
  records keep every experimental field; the operational store receives a
  strict subset.
- The delivery boundary is explicit: a collector must be told
  `--incident-service-url` before anything is published. There is no default
  endpoint, no discovery, and no background publishing.

## 4. Data model

SQLite (stdlib `sqlite3`), schema auto-created on startup, foreign keys on, a
5 s busy timeout, `journal_mode = WAL` where the platform supports it, one
connection per call (never a global uncommitted connection), and all writes in
an explicit `BEGIN IMMEDIATE` transaction.

`telemetry_observations` — `observation_id` (primary key), `observed_at`,
`service_name`, `window_seconds`, `request_count`, `error_count`,
`error_rate_pct`, `avg_latency_ms`, optional `avg_success_latency_ms`,
`avg_error_latency_ms`, optional `source_run`, and server-side `received_at`.
No experimental field has a column, so experimental evidence cannot be stored
even accidentally.

`alerts` — `alert_id` (primary key), `status`, `service_name`, `severity`,
`condition`, `summary`, `fired_at`, optional `observation_id`, `labels` (JSON
object of short strings), `incident_id` (foreign key, nullable), `first_seen_at`,
`last_seen_at`.

`incidents` — `incident_id` (`inc_<uuid4>`, generated by the server and never a
database row id), `service_name`, `severity`, `status`, `trigger_alert_id`,
`trigger_condition`, `trigger_summary`, `trigger_observation_id`,
`first_seen_at`, `last_seen_at`, `created_at`, `updated_at`, and `version`
starting at 1.

`incident_events` — `event_id` (autoincrement), `incident_id` (foreign key),
`sequence` (unique per incident, starting at 1), `event_type`,
`status_before`, `status_after`, `actor`, `reason`, `created_at`, `metadata`.

The public API never exposes database row ids, filesystem paths, or raw
telemetry blobs; an incident references observations by identifier only.

## 5. Telemetry API

`POST /api/v1/telemetry/observations`

Required: `observation_id`, `observed_at`, `service_name`, `window_seconds`,
`request_count`, `error_count`, `error_rate_pct`, `avg_latency_ms`.
Optional: `avg_success_latency_ms`, `avg_error_latency_ms`, `source_run`.

Validation is strict and never coerces:

| Rule | Rejection |
| --- | --- |
| non-empty stable `observation_id` (≤ 200 chars, not blank) | 400 |
| `observed_at` timezone-aware (offset required) | 400 |
| non-empty `service_name` (≤ 100 chars) | 400 |
| `window_seconds > 0` | 400 |
| `request_count >= 1`, `error_count >= 0`, `error_count <= request_count` | 400 |
| `0 <= error_rate_pct <= 100`, latencies `>= 0` | 400 |
| `source_run` non-empty when present | 400 |
| NaN / ±Infinity (including JSON `NaN` literals) | 400 |
| numeric string, boolean, list or object for a numeric field | 400 |
| any unknown field, including every experimental field | 400 |

Responses: `201` with `status: "created"`; `200` with
`status: "already_recorded"` for an identical redelivery; `409` when the same
`observation_id` arrives with different measurements (nothing is overwritten).

`GET /api/v1/telemetry/observations` — filters `service_name`, `since`
(timezone-aware), and `limit` (default 50, maximum 500; values outside the
bounds are refused with 400 rather than clamped). Newest first, deterministic
tie-break on `observation_id`, no unbounded reads.

`GET /api/v1/telemetry/observations/{observation_id}` — `200` or `404`.

## 6. Alert API — the only incident source

`POST /api/v1/alerts` accepts `alert_id`, `status` (`firing` | `resolved`),
`service_name`, `severity` (`low` | `medium` | `high` | `critical`),
`condition`, `summary`, `fired_at` (timezone-aware), optional `observation_id`,
and `labels` (bounded `string → string`, at most 32 entries, at most 128
characters per key and value; malformed, oversized, non-string, or blank-key
labels are refused).

When `observation_id` is supplied it must already be stored: an alert cannot
reference evidence that does not exist (`404`, and nothing is written). When it
is omitted, the incident records no observation reference — nothing is invented.

Responses: `201` when this request created a new alert row; `200` for an
identical redelivery, with `alert_recorded: false` (even when that delivery is
the one that first opens the incident, which the body still reports through
`incident_created`); `409` for conflicting reuse of an `alert_id`; `404` for an
`observation_id` that is not stored. A non-creation response never claims to
have created anything.

Alerts are the only creation path. The service never infers an alert from fault
configuration, `experiment_phase`, an HTTP 500 by itself, or a latency
threshold. An alert `summary` is data: it is stored as a string and is never
parsed, executed, or acted upon.

## 7. Incident lifecycle and state machine

The complete lifecycle is declared in one place
(`services/incident_service/schemas.py`) and exposed read-only at
`GET /api/v1/incidents/state-machine`:

```
OPEN ──► INVESTIGATING ──► RESOLVED        (terminal)
              └──────────► ESCALATED ─────► RESOLVED
```

- A firing alert creates exactly one incident, starting in `OPEN` with
  `version = 1` and event sequence 1 (`incident_created`).
- `POST /api/v1/incidents/{id}/transitions` takes `target_status`, optional
  `reason`, and `actor` ∈ {`system`, `operator`}. `agent` is deliberately not an
  allowed actor in this phase (400).
- Any transition not in the table above — including `OPEN → RESOLVED`,
  `OPEN → ESCALATED`, self-transitions, and anything out of `RESOLVED` — is
  refused with `409`, and nothing changes: no status change, no version
  increment, no event, no timestamps.
- A resolved alert resolves its incident only when the lifecycle permits
  (`INVESTIGATING`/`ESCALATED → RESOLVED`, actor `system`). If the incident is
  still `OPEN`, the response reports
  `{"applied": false, "reason": "transition_not_permitted"}` and no state is
  repaired silently.

## 8. Idempotency and conflicting reuse

- Repeated firing deliveries with the same `alert_id` map to one incident.
  `last_seen_at` may advance; `version`, `status`, and history do not change.
- A firing alert always links to an incident. If the identifier was first seen
  as `resolved` (no incident), the delivery that first reports `firing` opens
  the incident and links the alert to it.
- A linked incident that is already `RESOLVED` is never reopened: a later
  firing delivery updates the alert row, reports
  `{"applied": false, "reason": "incident_already_resolved"}`, and leaves the
  terminal incident and its history untouched (a new alert identity is required
  for a new incident).
- Repeated resolved deliveries stay idempotent (`already_resolved`), and the
  version does not move.
- An `alert_id` is immutable in `service_name`, `condition`, `fired_at`,
  `severity`, and any previously recorded `observation_id`. Conflicting reuse is
  refused with `409` and the stored alert and incident are left untouched;
  only `summary` and `labels` may be refreshed on a redelivery.
- An identical telemetry redelivery is a no-op (`already_recorded`); a
  conflicting reuse of an `observation_id` is `409`.

## 9. Incident events and audit trail

Incident detail reads are snapshot-consistent: `GET /api/v1/incidents/{id}`
assembles the incident row, its events, the true event count, and the
referenced observation identifiers inside one deferred read transaction
(`IncidentStore.get_incident_detail`), so a concurrent transition can never
produce a response that mixes versions, half-sees an event, or reports an event
count that disagrees with the returned history. Reads never take the write path,
and `BEGIN IMMEDIATE` remains the write-side transaction.

Every creation and every valid transition appends exactly one event, in the
same transaction as the state change. Sequence numbers are monotonic per
incident, `event_id` increases monotonically, and reading history is ordered.
There is no API route that updates or deletes events, and `PUT`/`PATCH`/`DELETE`
on incidents return `405`. Invalid transitions write nothing at all.

If the second write of a transaction fails, the first is rolled back: state and
history cannot diverge. This is verified by injecting a failing event write and
asserting that incident state, version, and history are unchanged (see §15).

The event log is an audit trail for incidents, not application-wide event
sourcing: no consumers, no replay, no projections.

## 10. Correlation model

```
incident ──► alert (alert_id) ──► observation_id ──► telemetry observation
```

`GET /api/v1/incidents/{id}` returns the incident metadata, `trigger`
(`alert_id`, `condition`, `summary`, `observation_id`), timestamps, `version`,
`event_count`, the ordered events, and `referenced_observation_ids` — the
observations reachable through the incident's alerts, deduplicated and sorted.
No telemetry payload is duplicated into the incident, and there is no log
search, trace search, RAG retrieval, or root-cause reasoning anywhere in this
service.

## 11. Persistence and restart behaviour

Default path `data/runtime/ares.db` (relative to the repository root), which is
Git-ignored; override with `ARES_INCIDENT_DB_PATH`. The directory is created on
startup, the schema is created if absent, and re-initialization is idempotent.
The Compose service mounts a named volume at `/app/data/runtime` and sets
`ARES_INCIDENT_DB_PATH=/app/data/runtime/ares.db`, so incident state survives
container restarts and rebuilds.

There is no separate database container: SQLite is a local prototype store for
one host, with single-writer semantics and WAL for concurrent readers. It is not
a distributed or high-availability design and is not certified for production
use.

## 12. Health, metrics, and logging

`GET /healthz` returns `200` only when the process is serving and SQLite is
usable (`{"status": "healthy", "service": "incident-manager", "database": "ok"}`);
otherwise `503` with `database: "unavailable"`. The body contains no paths and
no configuration values.

`GET /metrics` exposes minimal in-process counters, all namespaced
`ares_incident_*`:

- `ares_incident_telemetry_ingest_attempts_total`, `..._ingest_failures_total`,
  `..._observations_stored_total`, `..._observation_redeliveries_total`,
  `..._observation_conflicts_total`, and a per-service breakdown
  (`telemetry_ingest_by_service`, keyed by the recorded `service_name`);
- `ares_incident_alerts_received_total` (+ per severity),
  `..._alert_rejections_total`, `..._alert_identity_conflicts_total`;
- `ares_incident_incidents_created_total`;
- `ares_incident_transitions_total` (+ `..._system_total`,
  `..._operator_total`), `ares_incident_invalid_transitions_total`.

Counters are per process and reset on restart; they are diagnostic counts, not
billing or SLO data. No metrics backend, exporter, or collector is added.

Server-side logging is structured (one JSON object per line) and never echoes
submitted payloads. Persistence failures produce a `500`, a
`{"event": "store_failure", ...}` log record, and a body containing only a
generic detail plus the error class — never a database path.

## 13. Collector integration and the experimental/operational boundary

`scripts/collect_telemetry.py` gains three optional arguments:
`--incident-service-url`, `--ingest-timeout` (default 5 s, must be positive),
and `--source-run`. Without `--incident-service-url` the collector behaves
exactly as before: the same JSONL record, the same prints, no extra HTTP call.

With the flag, each window is published **after** the local record is written:

- the payload is the operational projection only — `observation_id`,
  `observed_at`, `service_name`, `window_seconds`, `request_count`,
  `error_count`, `error_rate_pct`, `avg_latency_ms`, optional subgroup
  latencies, optional `source_run`; optional values are omitted rather than sent
  as nulls, and the projection fails closed if a local or experimental field
  ever leaks into it;
- `observation_id` is derived deterministically from the recorded operational
  values (service, timestamp, window, counts, rates, latencies), so a repeated
  window maps to the same identifier and the incident service can treat it as an
  explicit no-op; it contains no filesystem path;
- the local JSONL record is never deleted, rewritten, or reordered, including
  when publication fails;
- exactly one bounded POST is attempted per window: no retry loop, no queue, no
  background publisher;
- a failed publication is printed, summarised on stderr, and makes the command
  exit non-zero, while the local record stays exactly as written.

The experimental contract is unchanged: `experiment_phase`, `fault_latency_ms`,
`fault_error_rate_pct`, `cpu_usage_pct`, `packet_loss_pct`, `detector_evaluated`,
`detector_result`, and `detector_skip_reason` remain local experimental fields
and are rejected by the operational store as unknown fields.

## 14. Operations: Compose stack and local commands

```bash
docker compose up --build                 # detector 8001, payment 8002, incident manager 8003
curl -s http://127.0.0.1:8003/healthz

# publish one real window's operational projection
python scripts/collect_telemetry.py --phase normal --requests 20 \
  --incident-service-url http://127.0.0.1:8003 \
  --output data/telemetry/run-phase-0.24.jsonl

# read it back
curl -s "http://127.0.0.1:8003/api/v1/telemetry/observations?service_name=payment_service&limit=5"

# submit an external alert (the only incident source)
curl -s -X POST http://127.0.0.1:8003/api/v1/alerts -H 'content-type: application/json' -d '{
  "alert_id": "alert-demo-1", "status": "firing", "service_name": "payment_service",
  "severity": "high", "condition": "error_rate_pct > 5",
  "summary": "Error rate above the configured threshold", "fired_at": "2026-10-05T10:15:00+00:00",
  "observation_id": "<an observation_id returned above>", "labels": {"team": "payments"}}'

# read the incident, then move it explicitly
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>
curl -s -X POST http://127.0.0.1:8003/api/v1/incidents/<incident_id>/transitions \
  -H 'content-type: application/json' \
  -d '{"target_status": "INVESTIGATING", "actor": "operator", "reason": "triage started"}'
```

The Compose `incident-manager` service has no `depends_on`, so the operational
stack does not wait for the detector; the detector's readiness and the payment
service's fault semantics are unchanged by this phase.

## 15. Failure contract, security review, acceptance evidence, limitations, and status boundary

**Failure contract.** Malformed payloads and out-of-range query parameters →
`400` with sanitized field locations (submitted values are not echoed);
unknown `observation_id` → `404`; invalid lifecycle transition or conflicting
reuse → `409`; persistence failure → `500` plus a structured server-side log.
There are no silent drops, no invented state, no coercion, no partial writes,
and no continuation after a failed transactional update.

**Security review.** All request bodies are strictly validated with unknown
fields rejected and bounded lengths; labels are bounded; telemetry estimates
require positive windows and `error_count <= request_count`; `0 <= error_rate_pct
<= 100`; non-finite values are refused; all SQL is parameterized with no
string-built SQL from user input; the API exposes no database paths, secrets, or
configuration; nothing is executed, and no Docker/Kubernetes/Git/LLM call is
made. Alert content is treated strictly as data: a `summary` containing
instructions is stored as a string and never interpreted. The service imports
only a stdlib plus FastAPI/Pydantic allowlist, which is asserted by a test.

**Acceptance evidence (local, without Docker).** Docker is not available in this
environment, so the Compose stack was reproduced with the same images' code
paths on the same ports:

| Step | Observed |
| --- | --- |
| `GET /healthz` on 8003 | `200`, `{"status":"healthy","service":"incident-manager","database":"ok"}`; `data/runtime/ares.db` auto-created |
| collector run with real traffic while the detector returned `503 detector_not_ready` | local JSONL written with all experimental fields; `ingested into the incident service (HTTP 201)`; exit `0` |
| detector stopped entirely, collector run again | payments still measured, detector skipped, `HTTP 201` ingestion, exit `0` |
| alert POST referencing the stored `observation_id` | `201`, one incident `OPEN`, `version 1`, `incident_created` event with the alert/condition/summary/observation trigger |
| duplicate firing delivery | `alert_recorded: false`, one incident, `version` still 1, transition reported as `repeat_firing_refreshed_last_seen` |
| `OPEN → RESOLVED` | `409`, state and history unchanged |
| invalid actor `agent` | `400`, state unchanged |
| `OPEN → INVESTIGATING → ESCALATED → RESOLVED` | `200` each; versions 2, 3, 4; event sequences 2, 3, 4 |
| `RESOLVED → OPEN` | `409` |
| conflicting `alert_id` reuse (`condition` changed) | `409`, stored alert/incident untouched |
| alert with unknown `observation_id` | `404`, no incident created |
| collector with unreachable `--incident-service-url` | exit `1`, failure printed, previously written JSONL bytes unchanged |
| service restart (same database file) | incident still `RESOLVED`, `version 4`, 4 events, trigger and observation references intact, 2 observations present |
| identical alert redelivery | `200` with `alert_recorded: false` (the first delivery was `201`); one incident, `version` unchanged; conflicting reuse still `409` |
| incident detail while a transition commits concurrently | one snapshot: the response is entirely pre-transition (`version 1`, `event_count 1`, one event) even though the transition committed during the read |

**Test coverage.** 157 tests in `services/incident_service/test_incident_service.py`
and 21 collector tests in `scripts/test_telemetry.py` (178 tests in the focused
run) cover validation refusal for every field class, non-finite and
coerced inputs, timezone handling, redelivery and conflict handling, the
lifecycle table and every refusal path, append-only history, transactional
rollback under an injected event-write failure, restart persistence, filters and
bounded limits, metrics deltas, and the collector's projection, failure
visibility, bounded single attempt, and JSONL preservation.

**Packaging boundary.** The root-context container builds (every Compose service
uses `context: .`) exclude local working data through the repository
`.dockerignore`: `data/telemetry/` and `data/runtime/` are never sent to the
Docker daemon, so a developer's local datasets and SQLite file cannot enter the
incident-manager image. `.gitignore` does not provide this protection.

**Limitations.** SQLite with WAL and a busy timeout is a local prototype store:
single host, single writer, process-local counters, no backup/retention policy,
no multi-replica coordination, and no authentication (any client that can reach
the port can write). The lifecycle is deliberately small and the actor set
excludes `agent`. Telemetry values are accepted as reported: the service does
not verify that a client's measurements are truthful. Alert delivery semantics
are at-least-once from the client's perspective; the service provides
idempotency, not exactly-once delivery.

**What this phase does not prove.** It does not establish detector accuracy,
does not enable or serve detector weights (`POST /api/v1/detect` still returns
`503 detector_not_ready`), does not make the platform autonomous, does not add
remediation, and is not production-ready or production-certified. Nothing here
should be read as an incident-response capability.

## Operational safety hardening

A focused pass constrains the local prototype's exposure boundaries without
adding a new feature phase. These changes are hardening, not authentication or
production security.

**Docker build context.** The root `.dockerignore` excludes `.env` and `.env.*`
files (at any depth) from root-context builds, so a developer's local
environment/secret files cannot enter the anomaly-detector, payment-target, or
incident-manager images. Required build inputs (services/, scripts/, schemas/)
remain available.

**Compose host ports.** All three Compose services bind host ports to loopback
(`127.0.0.1:8001`, `127.0.0.1:8002`, `127.0.0.1:8003`). Container-internal
server bindings and healthchecks are unchanged. Container-to-container
communication by service names still works.

**Chaos injection.** Both ingress paths (the POST body and the `x-ares-chaos`
header) validate through the same `ChaosPayload` schema. Parameter bounds are
enforced: `latencyMs` 0–10,000 ms, `durationSec` 1–5 s, `targetService` max 100
characters. Strict integer validation rejects booleans and floats. `packetLoss`
is not implemented and is rejected if supplied. The base-service endpoint only
accepts `targetService="base_service"`; a different target name is rejected
rather than silently injecting a local fault under a remote name.
Scenario/parameter mismatches (e.g. `durationSec` on `network_delay`) are
rejected rather than silently ignored. Malformed or non-object header values
return 400 without invoking the injector or incrementing success counters.

**Incident metric cardinality.** Per-service metric counters are bounded to at
most 64 distinct service names. Additional unseen names are aggregated into one
`__other__` overflow bucket. This is a metrics-only restriction: telemetry rows
with overflow service names are still persisted normally, and global counters
are unaffected. The overflow bucket label is reserved so a caller-supplied
service name equal to `__other__` is mapped to the same bucket. The
check-and-assign operation is protected by a lock for thread safety.

**What this is not.** These changes do not add authentication, authorization,
remote-exposure guarantees, or production security. The system remains a local
prototype. Remote deployment still requires a separate security review.
