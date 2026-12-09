# Phase 0.26 — Read-Only Investigation Engine

Status: implemented and locally validated (Phase 0.26).  
Scope: one read-only endpoint, `GET /api/v1/incidents/{incident_id}/investigation`, that consumes a Phase 0.25 evidence snapshot and produces a deterministic, evidence-bounded investigation report.

> **Phase 0.26 reasons over evidence; it does not determine root cause.** The report describes observable patterns, candidate hypotheses, evidence gaps, and explicit limitations. It draws no causal conclusion, proposes no remediation, and changes no state.

## 1. Objective

Phase 0.25 provided a read-only evidence snapshot that assembles what ARES actually holds for an incident. Phase 0.26 adds a deterministic investigation layer that reasons over that snapshot to produce:

- Observable patterns in error rates and latency around the alert anchor
- Joint metric patterns (whether both metrics move in the same direction)
- Explicit evidence sufficiency assessment
- Evidence gaps (including unavailable modalities)
- Limitations and scope statements

It deliberately does not answer "why did this happen" or "what should we do about it".

## 2. Investigation report contract

`GET /api/v1/incidents/{incident_id}/investigation` returns `InvestigationReport`:

```json
{
  "investigation_format_version": 1,
  "incident_id": "inc_...",
  "evidence_format_version": 1,
  "evidence_sha256": "...",
  "summary": {
    "error_rate_pattern": "increasing",
    "latency_pattern": "increasing",
    "joint_pattern": "increasing",
    "correlation_status": "valid",
    "evidence_gaps": [...]
  },
  "findings": [
    {
      "finding_id": "error-rate-pattern-v1",
      "rule_id": "error-rate-pattern",
      "rule_version": 1,
      "status": "observed",
      "title": "Error rate increased after alert",
      "description": "...",
      "direction": "increasing",
      "measurements": {
        "before_value": 2.5,
        "after_value": 17.5,
        "before_count": 2,
        "after_count": 2,
        "delta": 15.0,
        "unit": "percent"
      },
      "supporting_evidence": [...],
      "contradictory_evidence": [],
      "limitations": [...]
    }
  ],
  "data_sufficiency": {
    "observations_before_anchor": 2,
    "observations_after_anchor": 2,
    "observations_straddling_anchor": 0,
    "trigger_observation_present": true,
    "telemetry_truncated": false,
    "timeline_truncated": false,
    "correlation_valid_for_investigation": true,
    "window_before_seconds": 300,
    "window_after_seconds": 300,
    "minimum_observations_per_side": 2,
    "sufficient_for_comparison": true
  },
  "evidence_gaps": [...],
  "limitations": [...],
  "investigation_sha256": "..."
}
```

`investigation_format_version` remains `1` (`INVESTIGATION_FORMAT_VERSION`); adding `timeline_truncated` and `correlation_valid_for_investigation` to the still-unmerged report does not bump it. A consumer that does not recognise the version must refuse the document rather than interpret it optimistically.

**Correlation validity gate (Finding G)**: a metric comparison is classified only when the Phase 0.25 snapshot's correlation is effectively valid for investigation — `valid_for_investigation` is true, the source `status` is `valid`, the incident/trigger service checks agree, and the trigger-observation metadata agrees with the snapshot's trigger reference. When the alert carries **no** observation reference (Phase 0.25's documented not-applicable case: `trigger_observation_state` is `not_referenced` and the observation check is `"unknown"`), the correlation remains valid.

If the correlation is `invalid`, `unknown`, or internally inconsistent, every metric and joint finding is `insufficient_evidence` with `direction = "unknown"` — even when observation counts alone meet the sample minimum. `summary.correlation_status` stays faithful to the source snapshot, while `data_sufficiency.correlation_valid_for_investigation` exposes the effective decision. Correlation validity validates linkage consistency only; it is not causal proof.

**Supported evidence version**: `investigate()` requires `evidence_format_version == 1` (`EVIDENCE_FORMAT_VERSION`) exactly, checked before any classification or rule. Any other value (e.g. `2` or `0`) raises `UnsupportedEvidenceFormatVersion` (a `ValueError`) — the version is never coerced, defaulted, or reinterpreted. At the HTTP boundary this internal-contract failure maps to a generic `500 {"detail": "investigation unavailable", "error_type": "UnsupportedEvidenceFormatVersion"}` with no traceback/SQL/internals and no success-shaped report; it deliberately does not use the validation (`400`) or not-found (`404`) shapes.

## 3. Finding statuses

Each finding has one of four precise statuses:

- `observed`: the pattern satisfies its documented rule with sufficient evidence
- `not_observed`: evidence is sufficient to evaluate the rule, and the pattern is absent
- `contradicted`: explicit evidence contradicts a specific proposition
- `insufficient_evidence`: cannot evaluate the rule due to missing/insufficient data

`not_observed` is permitted only when evidence is sufficient to evaluate the rule. `contradicted` requires explicit evidence that contradicts a specific proposition; it must not mean merely that a pattern failed to appear. `insufficient_evidence` remains distinct from both.

## 4. Evidence classification

Observations are classified relative to the anchor (`incident.first_seen_at`):

- **before**: observation window ends before anchor (`observed_at <= anchor`)
- **after**: observation window starts after anchor (`observed_at - window_seconds > anchor`)
- **straddling**: observation window overlaps anchor (`observed_at > anchor AND observed_at - window_seconds <= anchor`)

An observation's measurement window is `[observed_at - window_seconds, observed_at]`. Straddling observations are not silently counted as exclusively pre- or post-alert; they are reported separately in `data_sufficiency.observations_straddling_anchor` and referenced as context in findings.

## 5. Rules (v1)

### Error-rate pattern

Compares median `error_rate_pct` before and after the anchor. Reports direction (`increasing`, `decreasing`, `stable`) and actual values. Uses a 0.5% threshold for direction changes.

**Rule**: `median(after) - median(before) > 0.5%` → increasing; `< -0.5%` → decreasing; else stable.

**Minimum evidence**: `MIN_OBSERVATIONS_PER_SIDE = 2` observations on each side of the anchor. **Truncation fails closed**: if `telemetry.truncated` is true, both metric findings and the joint finding are `insufficient_evidence` with `direction = "unknown"` (never increasing/decreasing/stable, and never reinterpreted as `not_observed`/`contradicted`), `sufficient_for_comparison` is false, and a gap/limitation states truncation prevents a complete before/after comparison. Medians/counts over the returned subset are retained only as clearly-marked partial descriptive measurements. The Phase 0.25 snapshot has no per-side omission metadata, so omitted rows cannot be proven irrelevant.

**Correlation fails closed independently**: when the Phase 0.25 correlation is `invalid`, `unknown`, or internally inconsistent, no metric direction is classified even if counts and truncation pass (see §2).

### Latency pattern

Compares median `avg_latency_ms` before and after the anchor. Reports direction and actual values. Uses a 10% relative threshold or 10ms absolute threshold (whichever is larger).

**Rule**: `median(after) - median(before) > max(before * 0.1, 10ms)` → increasing; `< -max(...)` → decreasing; else stable.

**Minimum evidence**: `MIN_OBSERVATIONS_PER_SIDE = 2` observations on each side, untruncated telemetry, and an effectively valid correlation (§2).

### Joint metric pattern

Reports whether both error rate and latency move in the same direction. Does not treat this as causal evidence.

**Rule**: Both increasing → `increasing`; both decreasing → `decreasing`; both stable → `stable`; opposite directional → `unknown`; **mixed** (one stable, one directional) → `unknown` with title/description explicitly saying "mixed pattern" and naming each component direction — a mixed pair is never labelled stable; an `unknown` component → `unknown` ("cannot be stated"). If either component is `insufficient_evidence`, the joint finding stays `insufficient_evidence`. The direction enum is **not** extended with `mixed`.

**Evidence references**: every finding's references identify real evidence via `observation_id` or `event_sequence` (schema-enforced; a timestamp alone is not an identity). Joint references are the deduplicated actual component references — deterministic, context never promoted to support, and no placeholder/empty reference is ever emitted; insufficient joint findings carry no fabricated reference.

**Minimum evidence**: Both component findings must have `status != "insufficient_evidence"`.

## 6. Data sufficiency

`data_sufficiency` reports:

- `observations_before_anchor`: count of observations classified as before
- `observations_after_anchor`: count of observations classified as after
- `observations_straddling_anchor`: count of observations whose windows overlap the anchor
- `trigger_observation_present`: whether the trigger alert's referenced observation exists
- `telemetry_truncated`: whether the telemetry window was truncated by the limit
- `timeline_truncated`: whether the incident-event timeline was truncated (populated exactly from `snapshot.timeline.truncated`; separate from telemetry truncation — it means the returned timeline is incomplete and no claim requiring a complete event history can be made, but it does **not** by itself prove telemetry incomplete and does not suppress independent telemetry-only comparisons)
- `correlation_valid_for_investigation`: the effective fail-closed correlation gate (§2). It can be false even when the source's `valid_for_investigation` claims true, because contradictory metadata invalidates the linkage.
- `window_before_seconds`, `window_after_seconds`: the requested window bounds
- `minimum_observations_per_side`: the named constant (2)
- `sufficient_for_comparison`: minimum counts on both sides **and** untruncated telemetry **and** `correlation_valid_for_investigation` is true

When `sufficient_for_comparison` is false, all pattern findings have `status = "insufficient_evidence"`.

## 7. Evidence gaps

`evidence_gaps` lists explicit gaps in the evidence, including:

- Insufficient observations before or after the anchor
- Missing trigger observation
- Truncated telemetry (`Telemetry window truncated by limit`)
- Truncated timeline (`Incident timeline truncated by limit`, a separate gap)
- Invalid, unknown, or internally inconsistent correlation (metric comparisons are then not classified)
- Unavailable modalities (logs, traces, service topology, deployment history, runbooks)

Each gap is a descriptive string, not a causal claim.

## 8. Limitations

`limitations` lists scope statements that apply to the investigation, including:

- Investigation is read-only and evidence-bounded
- Findings are descriptive patterns, not causal claims
- `first_seen_at` is alert ingestion time, not condition start time
- Logs, traces, topology, deployment history, and runbooks are not collected in Phase 0.25
- Correlation validates linkage consistency, not truthfulness of measurements
- `evidence_sha256` is an integrity identifier, not an authenticity signature
- Correlation-specific limitations when status is `invalid` or `unknown`; whenever the correlation gate blocks classification, a limitation states metric comparisons are not classified

## 9. Deterministic hashing

`investigation_sha256` is a SHA-256 over the canonical serialization of the investigation report with the hash field itself excluded:

```text
JSON with sorted keys, UTF-8 encoding, UTF-8 characters preserved,
compact separators and no insignificant whitespace
```

Consequences:

- The same evidence snapshot and same requested parameters always produce the same hash
- Changing one observation, one event, or one finding changes the hash
- The body contains no wall-clock timestamp, request identifier, or random value

The hash is an **integrity identifier, not an authenticity signature**. It proves that a report has not changed, not who produced it.

## 10. Read-only guarantees

The investigation endpoint is a reader:

- The evidence snapshot is read through the existing coherent read boundary in `IncidentStore.get_incident_evidence()`
- The investigation engine is pure: no HTTP, database, model/executor, subprocess, shell, network, or other I/O logic or imports
- Proven by HTTP integration tests (Finding F): success contract + repeated-read determinism, evidence-identical `404`, parameter validation identical to the evidence endpoint (`400`), OpenAPI route/parameter/`InvestigationReport`/`timeline_truncated` contract, a write-denying SQLite authorizer permitting the valid request with zero denied writes, unchanged persistent DB content/values across repeated reads, exactly one `get_incident_evidence()` store read per request, and no model/executor/external call
- No incident status, version, event, alert, or observation is created, updated, or deleted
- The response is deterministic, so repeated reads cannot perturb state

## 11. API usage

```bash
# default window: ±300 s around the incident's first_seen_at, at most 50 observations
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/investigation

# explicit bounded window and limit (each side ≤ 900 s, limit ≤ 100)
curl -s "http://127.0.0.1:8003/api/v1/incidents/<incident_id>/investigation?before_seconds=600&after_seconds=120&limit=25"
```

Unknown incidents return `404` in the existing evidence error shape (`{"detail": "unknown incident_id", "incident_id": ...}`). Out-of-range parameters (`before_seconds`/`after_seconds` 0–900, `limit` 1–100) return `400`, identical to the evidence endpoint. An unsupported internal evidence version returns the generic `500` described in §2. The endpoint is documented in the OpenAPI schema at `/openapi.json`.

## 12. Security

- The endpoint takes an incident identifier and three bounded integers: no path, URL, shell string, or expression from the client reaches the database or the filesystem
- All SQL is parameterized; the service never builds statements from user input
- No subprocess, network client, or command execution exists in the investigation engine
- All alert and incident strings are treated as data, never executed or interpreted
- No database path, credential, environment value, raw SQL, or traceback is returned

Evidence is data. It is never executable instruction, and alert content that reads like an instruction is still only a string.

## 13. Explicit non-goals

Phase 0.26 adds no LLM, agent, agent loop, tool-calling model, RAG, FAISS, GAT, PPO, embedding store, memory system, vector database, root-cause prediction, remediation planning or execution, `kubectl`, Terraform, rollback automation, Kubernetes controller, autonomous state transition, dashboard integration, Prometheus server, OpenTelemetry Collector, Kafka, Redis, Postgres, new database, or new table for hypotheses, investigations, embeddings, or agents.

It also adds no statistical inference, no anomaly label, no causal claim, no numeric confidence, no risk score, and no remediation recommendation.

## 14. Future investigation boundary

This phase stops deliberately short of action:

```text
Phase 0.25  evidence snapshot            ← implemented
Phase 0.26  read-only investigation      ← this phase
Phase 0.27  bounded remediation planning ← future
Phase 0.28  safe execution/verification  ← future
```

The investigation engine consumes the Phase 0.25 evidence snapshot and reasons only over evidence ARES can prove existed — including the explicit statements about what was never collected. Nothing in Phase 0.26 performs, schedules, or hints at later steps.

## 15. Testing

The implementation includes focused pure-engine tests in `test_investigation.py` plus HTTP integration tests in `test_incident_service.py` covering:

- Deterministic output and hash stability (including sensitivity to telemetry/timeline truncation)
- Error-rate/latency patterns (increase, decrease, stable, insufficient) and telemetry-truncation fail-closed behaviour
- Full joint truth table including mixed (stable+directional) never labelled stable
- Unsupported evidence versions (`2`, `0`) rejected before interpretation; version `1` accepted
- Every evidence reference has a stable identifier; joint references are real, deduplicated, deterministic; no placeholders
- Timeline truncation reported separately without conflating telemetry truncation
- Correlation gate: valid no-reference and referenced cases stay eligible; invalid, unknown, unavailable-trigger, and contradictory snapshots withhold all metric/joint classification, with gap/limitation and hash sensitivity asserted
- Endpoint: success contract/repeat determinism, `404`, parameter validation, OpenAPI (including `correlation_valid_for_investigation`), write-denying authorizer, persistent-state invariance, single store read, unsupported-version `500`, no-I/O module imports
- Endpoint correlation gate: real invalid/unknown correlations return `200` reports with withheld classification; valid no-reference snapshots keep usable metric findings
- Correlation status preservation, evidence gaps/sufficiency, unavailable modalities, untrusted input safety, straddling handling, minimum-observation constants

All tests use fixed clocks/timestamps and temporary stores. No real fault-injection experiment is run.
