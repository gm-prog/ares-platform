# Phase 0.25 — Incident Evidence Snapshot & Read-Only Investigation Context

Status: implemented and locally validated (Phase 0.25).
Scope: one read-only endpoint, `GET /api/v1/incidents/{incident_id}/evidence`,
that assembles the evidence ARES actually holds for an incident into a single
deterministic, bounded, versioned snapshot.

> **Phase 0.25 assembles evidence; it does not determine root cause.** The
> snapshot reports what was recorded, how the records correlate, and which
> evidence sources are simply unavailable. It draws no conclusion, proposes no
> action, and changes no state.

## 1. Objective

Phase 0.24 left the operational layer with telemetry, alerts, incidents, and an
append-only event history stored as separate API concepts. Reconstructing "what
evidence existed for this incident" required a client to call several endpoints,
join them by identifier, and guess how far back telemetry was relevant.

Phase 0.25 collapses that into one canonical, read-only evidence boundary that a
future investigation engine can consume without knowing how ARES stores its
records. It answers:

- what incident is this, and which service does it affect?
- which alert caused it, and what did that alert say?
- which lifecycle transitions happened, in what order?
- what operational telemetry was stored around the incident?
- how do the incident, alert, and referenced observation actually line up?
- which evidence sources are available, and which are not?

It deliberately does not answer "why did this happen".

## 2. Evidence snapshot contract

`GET /api/v1/incidents/{incident_id}/evidence` returns
`IncidentEvidenceSnapshot`:

```json
{
  "evidence_format_version": 1,
  "incident": {
    "incident_id": "inc_...", "service_name": "payment_service",
    "severity": "high", "status": "OPEN",
    "first_seen_at": "...", "last_seen_at": "...",
    "created_at": "...", "updated_at": "...", "version": 1
  },
  "trigger": {
    "alert_id": "alert-...", "alert_status": "firing",
    "condition": "error_rate_pct > 5", "summary": "...",
    "severity": "high", "fired_at": "...", "observation_id": "obs-..."
  },
  "timeline": {"events": [], "event_count": 3, "truncated": false},
  "telemetry": {
    "window": {}, "observations": [], "observation_count": 8,
    "limit": 50, "truncated": false, "summary": {}, "trigger_observation": null
  },
  "correlation": {},
  "availability": {},
  "limitations": {},
  "evidence_sha256": "..."
}
```

`evidence_format_version` is `1` (`EVIDENCE_FORMAT_VERSION`). A consumer that does
not recognise the version must refuse the document rather than interpret it
optimistically; the field exists precisely so a future schema change is explicit
instead of silent.

The response never contains raw database rows, internal table names, SQLite
paths, environment values, or internal columns such as `received_at`. Two
explicit allow-lists in `services/incident_service/main.py`
(`_EVIDENCE_INCIDENT_FIELDS`, `_EVIDENCE_OBSERVATION_FIELDS`) project stored
records onto the contract, so an internal column or an experimental field cannot
leak into the evidence surface by accident.

## 3. Evidence time window

The telemetry window is anchored on the incident's `first_seen_at` and is always
bounded:

| Parameter | Default | Minimum | Maximum | Violation |
| --- | --- | --- | --- | --- |
| `before_seconds` | 300 | 0 | 900 | 400 |
| `after_seconds` | 300 | 0 | 900 | 400 |
| `limit` | 50 | 1 | 100 | 400 |

Out-of-range values are **rejected**, not clamped: a client asking for an
unbounded window receives an error rather than a silently narrowed answer, and an
`evidence_sha256` can never describe a window the caller did not request. The
window actually used is echoed in `telemetry.window`
(`anchor`, `before_seconds`, `after_seconds`, `window_start`, `window_end`), so
the response is self-describing.

## 4. Telemetry selection

Selection is exactly:

```text
service_name = incident.service_name
AND observed_at BETWEEN (first_seen_at - before_seconds) AND (first_seen_at + after_seconds)
```

- telemetry from other services is never included, however recent;
- the window is never widened silently;
- insertion order is irrelevant: results are ordered by `observed_at` ascending,
  then `observation_id` ascending, both deterministic and stable;
- the query is served by the existing `idx_telemetry_service_observed_at`
  index and bounded by `LIMIT`, so it never scans the telemetry table or loads
  unrelated incidents.

Each returned observation carries only the Phase 0.24 operational fields:
`observation_id`, `observed_at`, `service_name`, `window_seconds`,
`request_count`, `error_count`, `error_rate_pct`, `avg_latency_ms`,
`avg_success_latency_ms`, `avg_error_latency_ms`, `source_run`. The experimental
fields of the Phase 0.15–0.23 pipelines (`experiment_phase`, `fault_latency_ms`,
`fault_error_rate_pct`, `cpu_usage_pct`, `packet_loss_pct`, `detector_result`,
`detector_skip_reason`) are not part of the contract, are not stored in the
operational tables at all, and are asserted absent by test. The evidence layer
must never turn experimental controls into "observations".

`telemetry.summary` is arithmetic over the selected observations
(`observation_count`, `total_requests`, `total_errors`, min/max/mean of
`error_rate_pct` and `avg_latency_ms`). It is descriptive only: no anomaly,
causal, or root-cause semantics are attached, and a statistic over an empty set
is `null` rather than `0`, so absence is never reported as a measurement.

The trigger observation is fetched independently, by its identifier, and is not
part of this service-filtered selection. It is exposed in
`telemetry.trigger_observation` whenever the referenced row exists, even when it
belongs to another service or falls outside the window, so its identity stays
auditable. Its window state is decided from its own timestamp (see §6), never
from membership of `telemetry.observations`.

## 5. Incident timeline

`timeline.events` is derived entirely from the append-only `incident_events`
records, oldest first:

```json
{"sequence": 1, "event_type": "incident_created", "status_before": null,
 "status_after": "OPEN", "actor": "system", "reason": "...", "created_at": "..."}
```

Sequences ascend without gaps for a valid incident, no entry is invented, no
entry is mutated, and internal row identifiers (`event_id`) are not exposed.
`timeline.event_count` is the true total, so a truncated list is detectable; if
the platform event bound is ever reached, `truncated` and a limitation note say
so.

## 6. Correlation rules

`correlation` records whether the stored linkage is internally consistent:

```json
{
  "incident_service_matches_trigger": true,
  "trigger_observation_matches_incident_service": true,
  "observation_count": 8,
  "trigger_observation_present": true,
  "trigger_observation_in_window": true,
  "trigger_observation_state": "present_in_window",
  "status": "valid",
  "valid_for_investigation": true,
  "details": []
}
```

`status` is:

- `valid` — every applicable check passed;
- `invalid` — a stored check definitively failed (for example the referenced
  observation belongs to a different service than the alert);
- `unknown` — a check could not be evaluated from stored data (the trigger alert
  row is missing, or a referenced observation is no longer stored). `unknown` is
  never treated as a pass.

When the trigger alert references no observation at all, the observation check is
not applicable rather than unevaluable: the incident is still readable and the
status is `valid`, meaning "no inconsistency was found", not that an observation
was verified. `trigger_observation_matches_incident_service` remains `"unknown"`
in that case because there is nothing to compare.

`valid_for_investigation` is true **only** for `valid`. When the status is
`invalid` or `unknown`, `details` quotes the raw mismatch so the inconsistency is
auditable.

The trigger observation is represented explicitly — never hidden and never
inferred:

| State | Meaning |
| --- | --- |
| `present_in_window` | referenced, stored, and inside the evidence window |
| `present_outside_window` | referenced and stored, but outside the window (identity is still returned) |
| `referenced_not_found` | the alert referenced an observation that is not stored |
| `not_referenced` | the alert carried no observation reference |

> **`trigger_observation_state` describes temporal membership only.** It is
> computed from the referenced observation's own `observed_at`, compared against
> the declared window with **both endpoints inclusive**, and from nothing else.
> It is explicitly **not** a statement about whether the observation appears in
> `telemetry.observations`, which is a different set: that list is filtered to
> the incident's service and capped by `limit`.

The two questions are independent, and the implementation must treat them so:

- **Temporal membership** — `window_start <= observed_at <= window_end`. Drives
  `trigger_observation_in_window` and `trigger_observation_state`.
- **Service correlation** — `trigger_observation.service_name ==
  incident.service_name`. Drives
  `trigger_observation_matches_incident_service`, `correlation.status`, and
  `valid_for_investigation`.

A referenced observation can therefore be inside the window while being absent
from `telemetry.observations` for two different reasons, and neither one changes
its temporal classification:

- **cross-service** — the referenced observation belongs to another service and
  is deliberately excluded from the incident-service telemetry selection; it is
  reported as `present_in_window` with `correlation.status = invalid`, because
  the mismatch is a correlation failure, not a timing one;
- **truncated** — the referenced observation is inside the window but was cut
  from the response by `limit`; it is still reported as `present_in_window`,
  with `telemetry.truncated: true` describing the truncation.

Conversely, a service mismatch never implies `present_outside_window`, and an
observation outside the window is never described as missing. Deriving temporal
membership from membership of the service-filtered list is the specific defect
the regression suite in this phase guards against.

An incident whose data is inconsistent is still fully readable: the endpoint
reports the mismatch and changes nothing. It does not repair the alert, rewrite
the incident, or fabricate a substitute observation.

## 7. Evidence availability

`availability` states, for every evidence source, whether ARES has it:

```json
{
  "metrics": {"available": true, "reason": null, "count": 8},
  "incident_events": {"available": true, "reason": null, "count": 3},
  "alerts": {"available": true, "reason": null, "count": 1},
  "logs": {"available": false, "reason": "not_collected_by_phase_0_25"},
  "traces": {"available": false, "reason": "not_collected_by_phase_0_25"},
  "service_topology": {"available": false, "reason": "not_implemented_in_phase_0_25"},
  "deployment_history": {"available": false, "reason": "not_implemented_in_phase_0_25"},
  "runbooks": {"available": false, "reason": "not_implemented_in_phase_0_25"}
}
```

> **Missing logs, traces, topology, deployment history, and runbooks are reported
> as unavailable and are never fabricated.** No HTTP status is converted into
> trace data, no `observation_id` is presented as a `trace_id`, and no
> dependency or deployment event is invented.

The invariant is that absence of a signal is explicit rather than silently
interpreted as "no evidence". When an incident has no telemetry in the window,
`metrics.available` stays `true` with `count: 0` and the reason
`"no observations within requested evidence window"` — which is a statement about
storage, not about the health of the service.

## 8. Deterministic hashing

`evidence_sha256` is a SHA-256 over the canonical serialization of the evidence
document with the hash field itself excluded:

```text
JSON with sorted keys, UTF-8 encoding, UTF-8 characters preserved,
compact separators and no insignificant whitespace
```

Consequences, all asserted by test:

- key order and whitespace are irrelevant;
- the same database state and the same query parameters always produce the same
  hash;
- changing one observation, one event, or one incident field changes the hash;
- the body contains no wall-clock timestamp, request identifier, or random value,
  so two reads of unchanged state are byte-identical.

The hash is an **integrity identifier, not an authenticity signature**: it proves
that a document has not changed, not who produced it. It exists so a later
investigation layer can say "I reasoned over evidence snapshot X" without
ambiguity. If an operational timestamp is needed for logging, it belongs in the
server log, outside the canonical evidence body.

## 9. Read-only guarantees

The evidence endpoint is a reader:

- the whole snapshot (incident, timeline, trigger alert, trigger observation,
  and the nearby telemetry) is read through one store method,
  `IncidentStore.get_incident_evidence()`, inside one deferred read transaction
  on one connection — the same snapshot-consistency boundary established in
  Phase 0.24, so a concurrent transition or ingestion can never be half-visible;
- no incident status, version, event, alert, or observation is created, updated,
  or deleted; a test hashes every stored row before and after the request and
  requires the digest to be unchanged;
- a second test installs a SQLite authorizer that denies INSERT/UPDATE/DELETE and
  DDL during the request: the request still succeeds, proving no write statement
  is even attempted;
- the response is deterministic, so repeated reads cannot perturb state.

## 10. Missing signals

`limitations.notes` lists the scope statements that apply to the snapshot, and
`limitations.not_collected` names the sources that do not exist in ARES yet.
Notes are deterministic given the same state and parameters, and are extended
when telemetry or the timeline is truncated, when the correlation is invalid, or
when it could not be evaluated.

## 11. API usage

```bash
# default window: ±300 s around the incident's first_seen_at, at most 50 observations
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/evidence

# explicit bounded window and limit (each side ≤ 900 s, limit ≤ 100)
curl -s "http://127.0.0.1:8003/api/v1/incidents/<incident_id>/evidence?before_seconds=600&after_seconds=120&limit=25"
```

Unknown incidents return `404` in the existing error shape
(`{"detail": "unknown incident_id", "incident_id": "..."}`) and no evidence
document is produced. Out-of-range parameters return `400`. The endpoint is
documented in the OpenAPI schema at `/openapi.json`.

## 12. Security

- the endpoint takes an incident identifier and three bounded integers: no path,
  URL, shell string, or expression from the client reaches the database or the
  filesystem;
- all SQL is parameterized; the service never builds statements from user input;
- no subprocess, network client, or command execution exists in the service
  (asserted by an import allow-list test and a runtime import guard);
- no database path, credential, environment value, raw SQL, or traceback is
  returned — store failures keep the existing `500` + structured server-side log
  behaviour from Phase 0.24;
- existing bounded-query rules are preserved and extended (window and limit
  bounds above).

Evidence is data. It is never executable instruction, and alert content that
reads like an instruction is still only a string.

## 13. Limitations

- Telemetry evidence covers only stored operational observations for the
  incident's service inside the declared window; anything outside it is not
  evidence for this snapshot (narrow the window or widen it explicitly).
- Only metrics of the form Phase 0.24 records exist. There are no logs, traces,
  topology, deployment history, or runbooks to correlate.
- Correlation validates linkage consistency (incident ↔ alert ↔ observation). It
  does not verify that the measurements themselves are truthful; ARES accepts
  what a collector reports.
- The evidence window is anchored on `first_seen_at`, which is the time the
  alert was ingested, not necessarily the time the underlying condition began.
- `evidence_sha256` detects change; it is not an authenticity signature.
- SQLite with WAL remains a local prototype store: single host, no
  authentication. The evidence endpoint inherits those properties.

## 14. Explicit non-goals

Phase 0.25 adds no LLM, agent, agent loop, tool-calling model, RAG, FAISS, GAT,
PPO, embedding store, memory system, vector database, root-cause prediction,
remediation planning or execution, `kubectl`, Terraform, rollback automation,
Kubernetes controller, autonomous state transition, dashboard integration,
Prometheus server, OpenTelemetry Collector, Kafka, Redis, Postgres, new
database, or new table for hypotheses, investigations, embeddings, or agents.

It also adds no statistical inference, no anomaly label, and no causal claim.

## 15. Future investigation boundary

This phase stops deliberately short of reasoning:

```text
Phase 0.25  evidence snapshot            ← this phase (read-only)
     ↓
Phase 0.26  read-only investigation engine / hypothesis reasoning
     ↓
Phase 0.27  bounded remediation planning
     ↓
Phase 0.28  safe execution and verification
```

The future investigation engine consumes this endpoint and reasons only over
evidence ARES can prove existed — including the explicit statements about what
was never collected — instead of an unbounded telemetry dump or an imagined
context. Nothing in Phase 0.25 performs, schedules, or hints at those later
steps.
