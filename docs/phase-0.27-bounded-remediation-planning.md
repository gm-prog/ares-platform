# Phase 0.27 — Bounded Remediation Planning

Status: implemented as a read-only planning boundary.  
Endpoint: GET /api/v1/incidents/{incident_id}/remediation-plan

> Phase 0.27 produces a bounded, non-executable plan for closing evidence gaps and obtaining human review. It does not select a service-changing operation, claim root cause, or authorize execution.

## 1. Objective

Phase 0.25 assembles the evidence ARES actually stores. Phase 0.26 describes evidence-bounded metric patterns and evidence sufficiency. Phase 0.27 turns those findings into a small, deterministic set of prerequisites for a human-owned remediation decision.

The planner deliberately does not claim that a metric pattern identifies a cause. A higher error rate or latency may have multiple explanations, and ARES currently has no logs, traces, service topology, deployment history, or runbooks to discriminate between them.

## 2. Input and integrity boundary

The endpoint performs one call to the existing coherent evidence-store read, builds one Phase 0.25 evidence snapshot, passes that exact snapshot through the Phase 0.26 investigation engine, and passes the resulting report to the pure planner.

The planner verifies:

- investigation format version is exactly 1;
- evidence format version is exactly 1;
- the investigation and evidence hashes are present;
- the report summary's evidence gaps match the report-level evidence gaps;
- recomputing the canonical Phase 0.26 report hash produces the supplied investigation_sha256.

Unsupported versions and a missing or inconsistent hash fail closed with a generic HTTP 500 response. No second database read is performed.

## 3. Plan contract

The response is RemediationPlan with remediation_plan_format_version 1. It carries the incident identifier, source evidence and investigation hashes, a deterministic status, blocking reasons, missing evidence source identifiers, bounded steps, limitations, and remediation_plan_sha256.

The only statuses are:

- blocked — the current report has unavailable evidence, incomplete telemetry or timeline, invalid correlation, or findings that remain insufficient;
- review_required — the declared evidence gates pass, but an accountable human must still review and propose any specific change.

There is no ready-to-execute or approved status in Phase 0.27. The top-level remediation_authorized and execution_allowed fields are literal false values. Every step also requires human approval and has execution_allowed=false.

## 4. Bounded step types

At most four steps are emitted:

1. preserve_evidence — record the incident ID, evidence_sha256, and investigation_sha256 without changing the evidence;
2. collect_evidence — manually obtain missing logs, traces, topology, deployment history, runbooks, or resolve the specific evidence gates reported by Phase 0.26;
3. human_review — assess cited findings as descriptive signals, establish a cause independently, and document scope, impact, preconditions, rollback approach, and observable verification criteria;
4. hold — make no service, incident, alert, observation, deployment, database, or infrastructure changes through this plan.

The planner maps only known, system-authored evidence-gap prefixes to fixed guidance. It does not copy arbitrary alert text or unknown gap text into plan instructions. Evidence identifiers in supporting_finding_ids are limited to findings whose Phase 0.26 status is observed.

The collect_evidence step contains manual instructions only. It emits no shell commands, URLs, API calls, tool invocations, Kubernetes or Terraform operations, rollback instructions, or executor payloads.

## 5. Current expected behavior

Phase 0.25 currently reports logs, traces, service topology, deployment history, and runbooks as unavailable. Each is a prerequisite for a defensible service-change proposal. Therefore plans produced from the current evidence contract are blocked, even where the before/after metric comparison itself is sufficient.

This is intentional. The endpoint is useful because it makes the evidence required for a future human decision explicit; it does not turn metric movement into a guessed fix. A future report may reach review_required after the relevant evidence sources are actually collected and the declared data gates pass, but that status still does not authorize a change.

## 6. Determinism

The plan is deterministic for the same validated investigation report. remediation_plan_sha256 is SHA-256 over canonical JSON with sorted keys, compact separators, UTF-8 encoding, and the hash field excluded. The plan is bound to both upstream hashes. It is an integrity identifier, not an authenticity signature.

## 7. Read-only and security guarantees

- One coherent evidence-store read per API request.
- No database writes, state transitions, alert updates, telemetry updates, or new tables.
- The planner is a pure Python module with no database, network, subprocess, model, or executor imports.
- Alert text and unknown evidence-gap text are never interpreted as instructions or copied into plan actions.
- Output has a hard maximum of four steps and fixed, allow-listed step kinds.
- Every step requires human approval; execution and remediation authorization are always false.

## 8. Explicit non-goals

Phase 0.27 adds no root-cause diagnosis, causal inference, confidence or risk score, automatic remediation, LLM, agent loop, tool calling, runbook execution, kubectl, Terraform, deployment mutation, rollback execution, command generation, queue, scheduler, approval workflow, new database, or dashboard integration.

Phase 0.28 remains a separate future phase. Any future executor must have its own explicit authorization, preflight checks, constrained operation schema, idempotency and concurrency controls, post-action verification, and failure handling. None of those capabilities are introduced here.

## 9. API usage

Default evidence window:

    curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/remediation-plan

Explicit bounded window:

    curl -s "http://127.0.0.1:8003/api/v1/incidents/<incident_id>/remediation-plan?before_seconds=600&after_seconds=120&limit=25"

The query bounds and 404 behavior match the Phase 0.25 evidence and Phase 0.26 investigation endpoints. Invalid bounds return 400. The operation is documented in OpenAPI.
