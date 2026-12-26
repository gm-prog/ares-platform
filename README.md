# ARES — Autonomous Resilience & Engineering System

ARES is a prototype for exercising service resilience and detecting anomalies in service metrics.

## Current capabilities

- A FastAPI anomaly service defines a two-feature detector contract (`avg_latency_ms`, `error_rate_pct`); inference returns not-ready until trained weights exist.
- A FastAPI payment target simulates latency and request failures through configurable in-memory fault settings.
- A base service exposes Prometheus metrics, structured logs, trace identifiers, and application-level chaos scenarios.
- A traffic script, a Streamlit dashboard, and service tests support local exploration.

The React dashboard source is under `ares-dashboard/`. It is currently a standalone UI shell and is not connected to the service APIs. The root Docker Compose stack runs the anomaly detector and payment target; the base service is not included in that stack.

## Architecture

The project uses Python and FastAPI for its services, PyTorch for the anomaly autoencoder, Prometheus client instrumentation for telemetry, and React for the dashboard shell. Dockerfiles are provided for the services, and Kubernetes manifests are under `k8s/`.

## Run locally with Docker

From the project root, build and start the Compose services:

```bash
docker compose up --build
```

The anomaly detector listens on port `8001`; the payment target listens on port `8002`; the Phase 0.24 incident manager listens on port `8003`. All three provide `/healthz`. Use `/api/v1/detect` on the anomaly service, `/api/v1/pay` on the payment target, and `/api/v1/telemetry/observations`, `/api/v1/alerts`, and `/api/v1/incidents` on the incident manager.

The anomaly image targets `linux/amd64` because its pinned CPU PyTorch wheel
is the CPython 3.15 x86_64 (AMD64) build. Compose selects that platform for the
anomaly service with `platform: linux/amd64`. The `scripts/setup_env.sh` setup
path also requires Linux x86_64 with CPython 3.15 because it installs the same
AMD64 CPU PyTorch wheel. ARM64 developer hosts require working x86_64 emulation
(such as Docker Desktop's built-in emulation or QEMU) to use this setup path
and the anomaly image; without emulation, use an x86_64 host.

## Runtime support and container Python versions

The project-wide Python support floor is `>=3.13` (declared in `pyproject.toml`;
Ruff and Black target `py313`). CI runs the test suite on Python 3.13 and
builds, inspects, and tests each service image inside the built image. This
floor is separate from the stricter `scripts/setup_env.sh` requirement of Linux
x86_64 with CPython 3.15 for the pinned AMD64 CPU PyTorch wheel.

`scripts/ci/service_python_versions.json` is the CI expected-runtime
configuration. It records the expected Python version for each service image.
Service Dockerfiles retain their actual pinned base-image declarations. CI
builds each image from its Dockerfile, inspects the resulting Python runtime in
the built image, and checks that runtime against the expected versions in
`service_python_versions.json`; CI does not generate Dockerfiles from that
configuration file.

Each service image uses an official Python base image pinned by its
multi-arch manifest digest after per-service compatibility evaluation:

| Service | Container Python | Digest-pinned base image |
| --- | --- | --- |
| `incident_service` | 3.15.3 | `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a` |
| `anomaly_service` | 3.15.3 | `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a` |
| `payment_service` | 3.15.3 | `python:3.15.3-slim-trixie@sha256:0f67aa500f18586fe4e9bb124c4431661e28e5254fddab76027fc8b8fc751b8a` |
| `base_service` | 3.14.11 | `python:3.14.11-slim-trixie@sha256:6d1ef73b35eb9aa9e2e268517bc82e2e8ec7a74dbac397b46c70b020331084d0` |

The anomaly service installs CPU-only PyTorch from the pinned
`services/anomaly_service/requirements-torch-cpu.txt`
(`torch==2.16.0+cpu` from the official PyTorch CPU wheel index), not an
unqualified `torch` requirement. Test-only dependencies are kept in each
service's `requirements-test.txt` and installed into ephemeral CI test layers
rather than production images.

Base-image re-pins follow the owner-approved on-demand, per-image policy
recorded in
`review-artifacts/phase-0.28.2-implementation-authorization-proposal.md`
(Section 3 Choice 6; approver `gm-prog`, approval dated 2026-12-25): there is no fixed
calendar schedule; the owner may request a review at any time, and reviews are
triggered by relevant Python/OS/dependency releases, security issues, or
runtime-support changes, with each service image evaluated independently.
Initial Phase 0b runtime evidence is recorded in
`review-artifacts/phase-0.28.2-phase-0b-runtime-evidence.md`.

## Development status

This is a recovered prototype baseline, not a production-ready resilience platform. The anomaly autoencoder has no trained weights, so anomaly accuracy has not been established. Its rolling threshold baseline is in-memory process-local state and resets when the service restarts. Fault injection is application-level simulation, and the React shell is not integrated with the APIs. See the service tests and individual `requirements.txt` files when developing locally.

Repository governance on private GitHub Free (what is and is not server-enforced, the feature-branch → PR → exact-head CI workflow, and the optional local Git hooks) is documented in [`docs/development/github-free-governance.md`](docs/development/github-free-governance.md).

## Payment telemetry collection and replay

The Phase 0.17 workload report includes MEDIUM−LOW, HIGH−MEDIUM, and HIGH−LOW comparisons using one normal mean per eligible source/run before across-run summarization. To separately audit whether existing Phase 0.15 controlled faults coincided with a change in achieved workload, pass those inputs explicitly with `--fault-telemetry data/telemetry/phase-0.15/**/*.jsonl`; profile aggregates weight each eligible source/run once and are descriptive, not causal estimates.

The local collector sends real requests to the payment service and writes one JSONL observation per traffic window under `data/telemetry/`. Run `python scripts/collect_telemetry.py --phase normal` for one explicitly labelled window, or `python scripts/test_pipeline.py` for a one-window normal/degraded/recovery experiment. Both services should be running locally.

For a repeatable campaign, run `python scripts/run_telemetry_campaign.py --windows-per-phase 10 --requests 10 --interval 0.1`. It records 10 normal, 10 degraded (500 ms latency and 50% configured errors), and 10 recovery windows in one JSONL file; request count and interval are configurable. It checks both services, appends through the shared collector, and resets injected faults to zero in a `finally` block. It prints a dataset inventory and refuses to append to a non-empty output file. Add `--payment-url`, `--anomaly-url`, or `--output` to select endpoints or the output path.

For normal-load signal qualification, verify the payment fault config is `0` latency and `0%` errors, then collect repeated windows into separate profile files. The existing collector supports `--windows`:

```bash
python scripts/collect_telemetry.py --phase normal --requests 20 --interval 0.20 --windows 8 --output data/telemetry/normal-load-low.jsonl
python scripts/collect_telemetry.py --phase normal --requests 20 --interval 0.10 --windows 8 --output data/telemetry/normal-load-medium.jsonl
python scripts/collect_telemetry.py --phase normal --requests 20 --interval 0.05 --windows 8 --output data/telemetry/normal-load-high.jsonl
python scripts/analyze_telemetry.py data/telemetry/normal-load-low.jsonl data/telemetry/normal-load-medium.jsonl data/telemetry/normal-load-high.jsonl
```

Those intervals are requested settings, not achieved rates. Analysis derives actual requests/sec from each measured window and groups by the `low`, `medium`, or `high` token in each separate filename. Check the configured faults remain zero during collection and reset them to zero afterward. The normal-load report describes latency, errors, successful/error request latency, collector-host CPU, and request-rate relationships; it does not change or evaluate the detector contract.

Replay an existing dataset with `python scripts/replay_telemetry.py data/telemetry/<run>.jsonl`. Add `--evaluate` to submit recorded `avg_latency_ms` and `error_rate_pct` values to the detector endpoint. Replay reads recorded metric values without changing them. The endpoint currently returns HTTP 503 (`detector_not_ready`) because no trained weights exist; malformed rows are reported and skipped.

Prepare a reproducible normal-only training candidate from the available telemetry directory with `python scripts/prepare_training_data.py data/telemetry/` (or pass individual JSONL files). Only explicitly labelled `experiment_phase=normal` rows are eligible; degraded, recovery, and legacy unlabelled rows are excluded. The candidate stores timestamp, source path, source line, and the ordered feature vector `[avg_latency_ms, error_rate_pct]`. Output defaults to the Git-ignored `data/telemetry/training/normal-candidate.jsonl`; use `--output` to select another path. The command reports invalid rows and duplicates, writes valid candidates without deduplicating, and exits with status 2 when its integrity or latency-normalization gates fail. Its training-ready result means only that a first prototype fit can be attempted; it does not establish generalization, accuracy, or production readiness.

Validate a candidate detector artifact against the runtime contract with `python scripts/validate_detector_artifact.py --manifest path/to/manifest.json`. An artifact is a versioned JSON manifest plus a `torch.save` state dict; the loader enforces the frozen `[avg_latency_ms, error_rate_pct]` feature order, the runtime `2 → 8 → 2 → 8 → 2` architecture, the `DetectorNormalization` parameters, the runtime threshold policy, the weights SHA-256, and an explicit `approved` `promotion_status`. Nothing auto-loads: the detector adopts weights only through an explicitly configured manifest path, any failed validation leaves it not ready, and a rejected artifact (including the experimental `2 → 4 → 1 → 4 → 2` model) is never served. Readiness and safe artifact metadata are exposed at `GET /api/v1/detector/status`; no weights are committed and `POST /api/v1/detect` still returns `503 detector_not_ready`. See `docs/phase-0.20-detector-artifact-contract.md`.

Train and evaluate the runtime-compatible detector from explicitly normal data with `python scripts/train_runtime_detector.py --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload/low data/telemetry/phase-0.21-workload/medium data/telemetry/phase-0.21-workload/high --output-dir data/telemetry/training/phase-0.21/artifact --epochs 500 --batch-size 32 --learning-rate 0.01 --seed 42` (`--epochs`, `--batch-size`, `--learning-rate`, and `--seed` are the only training knobs; there are no architecture or threshold options). It fits normalization and weights from eligible normal windows only, evaluates whole-source/run walk-forward folds against the same mean-vector baseline using the runtime `2 → 8 → 2 → 8 → 2` architecture and the unchanged runtime threshold policy, and writes JSON/Markdown evidence under the ignored `data/telemetry/training/phase-0.21/`. The emitted artifact is always `promotion_status=draft`: weights stay under the ignored output directory, nothing auto-loads, `POST /api/v1/detect` keeps returning `503 detector_not_ready`, and the draft is refused by approved-only validation. The comparable model comparison uses the Phase 0.13 per-method training-error rule; the runtime-policy view is reported as raw measurements labeled `not_comparable_due_to_score_scale` and is not a model-quality verdict. See `docs/phase-0.21-runtime-detector-training.md`.

Record and re-check which dataset an experiment used with `python scripts/build_dataset_manifest.py --input data/telemetry/phase-0.21-independent data/telemetry/phase-0.21-workload --output data/telemetry/manifests/phase-0.22.json` and `python scripts/verify_dataset_manifest.py --manifest data/telemetry/manifests/phase-0.22.json`. A manifest records repository-relative portable paths, per-file SHA-256 over raw bytes, row and `experiment_phase` counts, timestamp bounds, source/run identities, and a canonical aggregate `corpus_sha256` that is deterministic for the same dataset bytes on any machine; the same document also records execution metadata (the creation timestamp, the code provenance of the building checkout, and the generation command with its output label) that legitimately varies between runs; `hash_algorithm` is a required manifest-v1 field and the builder validates its own output with the same contract the loader enforces, so an invalid manifest is never written. Verification is read-only, is validated strictly against the format schema, resolves every recorded path against an explicit base directory so a relocated dataset tree still verifies, and fails on missing, added, changed, or drifted inputs. `python scripts/train_runtime_detector.py` also accepts `--dataset-manifest <manifest.json>`: it verifies the supplied inputs against the manifest, refuses to train on any mismatch before loading data, and records the manifest identity in its evidence. Manifests are text-only and contain no observations, absolute paths, or secrets; telemetry and weights stay under the ignored `data/telemetry/` directory, nothing auto-loads, and `POST /api/v1/detect` keeps returning `503 detector_not_ready`. See `docs/phase-0.22-dataset-evidence-lineage.md`.

Evaluate an existing candidate artifact on an independent dataset with `python scripts/evaluate_detector_candidate.py --artifact-manifest path/to/artifact/manifest.json --dataset-manifest data/telemetry/manifests/phase-0.23-holdout.json --calibration-manifest data/telemetry/manifests/phase-0.23-calibration.json --dataset-base-dir . --evidence-dir data/telemetry/training/phase-0.23`. The evaluator consumes only explicit inputs (no default artifact path, no model discovery, no fallback), verifies the artifact with the Phase 0.20 loader and both datasets with the Phase 0.22 manifest verifier, refuses to compare when the artifact's recorded training sources overlap the evaluation sources, and never retrains: the scored weights are exactly the supplied artifact's bytes. It reports the candidate and the established mean-vector baseline separately per source/run for normal, degraded, and recovery windows under the comparable Phase 0.13 calibration rule, plus the frozen runtime-policy replay as a separate, non-comparable measurement, and emits a conservative machine-readable verdict (`superiority_demonstrated`, `no_demonstrated_advantage`, `inconclusive`, or `invalid_evaluation`) into JSON and Markdown evidence. A draft artifact may be evaluated but is never treated as approved: nothing is promoted, served, or auto-loaded, the runtime keeps returning `503 detector_not_ready`, and the conclusion is not a production or promotion claim. See `docs/phase-0.23-independent-detector-evaluation.md`.

Preview model-agnostic alert lifecycle behavior offline with `python scripts/backtest_alert_policy.py --candidate data/telemetry/training/normal-candidate.jsonl --telemetry data/telemetry/*.jsonl`. It compares the Phase 0.13 mean-vector baseline and experimental autoencoder decisions using configurable consecutive trigger/recovery windows; JSON and Markdown outputs go under the ignored `data/telemetry/training/phase-0.14/` directory. This does not enable serving or promote model weights; the anomaly API remains not ready.

Analyze one or more recorded datasets with `python scripts/analyze_telemetry.py data/telemetry/<run>.jsonl` (a directory argument discovers its top-level JSONL files). Explicit `experiment_phase` labels take precedence; legacy rows without them retain fault-metadata/row-order inference. The deterministic Markdown report includes derived `request_rate_rps = request_count / window_seconds`, phase-level request rate, latency, observed error rate, and host CPU. The report is written under `data/telemetry/analysis/`; analysis outputs and datasets are ignored by Git.

Request counts, HTTP/transport errors, request latency, window duration, and the current configured fault values come from the payment API interaction. Overall average latency includes all completed requests; `avg_success_latency_ms` and `avg_error_latency_ms` separately average observed elapsed time for 2xx responses and failed HTTP/transport requests. Either subgroup average is null when that window contains no requests in that group. `cpu_usage_pct` is a system-wide **collector host CPU** sample from optional `psutil`, never payment-service CPU; it is null if that measurement is unavailable. Each newly collected observation records `experiment_phase` as `normal`, `degraded`, or `recovery`; older JSONL observations remain readable with the phase unset.

For ARES, `packet_loss_pct` means the percentage of network-layer IP packets lost on the collector-to-payment-service path during the observation window, measured against packets sent on that path. The current collector has no packet counters at both ends of that flow. The payment API returns HTTP responses and does not expose packet counts; an HTTP 500 is an application error, and a request timeout/connection failure does not identify how many IP packets were lost. Host-wide adapter counters would not isolate this flow or observation window. Therefore `packet_loss_pct` remains null and remains in raw telemetry only. Detector extraction uses only `avg_latency_ms` and `error_rate_pct`; it does not send packet loss, host CPU, or request rate. The endpoint reports `detector_not_ready` until trained weights are provided, so observations are not marked detector-evaluated by a successful inference.

Obtaining this signal would require flow-attributable packet capture or counters at the relevant endpoints, with platform/deployment-specific permissions and correlation. That measurement path is not present in the current local prototype, so no approximation is labeled as service packet loss. Configured fault values remain separate from measured results and detector output. These JSONL files are local experiment records, not production-grade telemetry, and `data/telemetry/` is ignored by Git.

Collect separate controlled source/run files and qualify their evidence coverage with `python scripts/run_independent_telemetry_campaign.py --runs 6 --windows-per-phase 8 --degraded-latency-ms 500 --degraded-error-rate-pct 50 --output-dir data/telemetry/phase-0.15`, then `python scripts/qualify_telemetry_coverage.py data/telemetry/phase-0.15/*.jsonl`. This inventories experiment evidence only; separate files do not establish statistical independence or detector readiness.

Describe normal, degraded, and recovery telemetry by source/run with `python scripts/analyze_telemetry_evidence.py data/telemetry/phase-0.15/*.jsonl`. The deterministic Phase 0.16 JSON/Markdown analysis is written under ignored `data/telemetry/training/phase-0.16/`; windows are treated as observations within a run, not independent experiments.

Collect repeated normal-only runs at three requested workload presets with `python scripts/run_workload_normal_campaign.py --output-dir data/telemetry/phase-0.17` (defaults: 3 runs per preset, 8 windows per run, 10 requests per window; requested intervals 0.20/0.10/0.05 s for low/medium/high). Each run is a separate source file under `data/telemetry/phase-0.17/<preset>/`; requested intervals are experiment metadata, never achieved rates, and payment fault configuration is never changed. The runner stops on the first failed preset/run, preserves earlier files, and refuses to overwrite non-empty run files.

Audit workload-stratified normal robustness and fault/workload confounding with `python scripts/analyze_workload_robustness.py data/telemetry/phase-0.17/**/*.jsonl`. Windows are classified by achieved `request_count / window_seconds` into LOW (< 7.0 rps), MEDIUM (>= 7.0 and < 12.0 rps), and HIGH (>= 12.0 rps) engineering analysis bands — configurable with `--low-max-rps`/`--medium-max-rps`, based on earlier empirical normal-load observations, and never detector thresholds. The report cross-tabulates the requested preset (recovered from the source path) against the achieved band and summarizes achieved request rate by experiment phase to expose fault/workload confounding. Deterministic JSON/Markdown output is written under ignored `data/telemetry/training/phase-0.17/`; the detector feature contract remains `avg_latency_ms`, `error_rate_pct`.

Collect rate-preserved (open-loop) fault telemetry with `python scripts/run_rate_preserved_fault_campaign.py --output-dir data/telemetry/phase-0.19 --runs-per-profile 3 --windows-per-phase 8 --window-duration 5 --concurrency 64` (3 offered rates 5/10/16 rps x latency-only/error-only/combined x 3 runs; 8 normal, 8 degraded, and 8 recovery windows per source/run). Request start times follow a deterministic monotonic-clock schedule independent of response completion, so offered load stays fixed while faults change; `offered_request_rate_rps` and the scheduler lateness fields are optional experiment metadata only and never detector features. Check whether offered workload was actually preserved with `python scripts/analyze_phase_0_19_rate_preservation.py --input-dir data/telemetry/phase-0.19`; see `docs/phase-0.19-rate-preserved-fault-experiment.md`. Raw telemetry and reports stay ignored under `data/telemetry/`.

## Phase 0.24 operational telemetry and incident state

Start the stack as usual (`docker compose up --build`); the `incident-manager` service listens on port `8003` and keeps its SQLite file in the named volume `ares-incident-data`, so incident state survives restarts.

Enable ingestion by pointing the collector at that service explicitly — without the flag the collector behaves exactly as before:

```bash
python scripts/collect_telemetry.py --phase normal --requests 20 \
  --incident-service-url http://127.0.0.1:8003 --output data/telemetry/run-phase-0.24.jsonl
```

Each window's local JSONL record is written first and is never modified by ingestion; only operational measurements (`service_name`, window, requests, errors, error rate, latencies, deterministic `observation_id`, optional `source_run`) are published. A failed publication is printed and the command exits non-zero while the local record stays intact.

Query what was stored:

```bash
curl -s "http://127.0.0.1:8003/api/v1/telemetry/observations?service_name=payment_service&limit=5"
curl -s http://127.0.0.1:8003/api/v1/telemetry/observations/<observation_id>
```

Submit a test alert — the alert API is the only incident source, and an `observation_id` may only reference an observation that is already stored:

```bash
curl -s -X POST http://127.0.0.1:8003/api/v1/alerts -H 'content-type: application/json' -d '{
  "alert_id": "alert-demo-1", "status": "firing", "service_name": "payment_service",
  "severity": "high", "condition": "error_rate_pct > 5",
  "summary": "Error rate above the configured threshold",
  "fired_at": "2026-10-05T10:15:00+00:00",
  "observation_id": "<observation_id from above>", "labels": {"team": "payments"}}'
```

Query the resulting incident and move it only along the explicit lifecycle (`OPEN -> INVESTIGATING -> RESOLVED`, `INVESTIGATING -> ESCALATED`; anything else is a `409` and changes nothing):

```bash
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>
curl -s -X POST http://127.0.0.1:8003/api/v1/incidents/<incident_id>/transitions \
  -H 'content-type: application/json' \
  -d '{"target_status": "INVESTIGATING", "actor": "operator", "reason": "triage started"}'
```

Status boundary: nothing here is autonomous. Alerts are external input, the incident service never detects anomalies, never reads detector readiness, never infers alerts from fault configuration, and performs no remediation. The detector is not enabled by this phase and `POST /api/v1/detect` still returns `503 detector_not_ready`; the operational store is a local SQLite prototype (`data/runtime/ares.db`, Git-ignored), not a production database or an incident-response capability. See `docs/phase-0.24-operational-telemetry-incident-state.md`.

## Phase 0.25 incident evidence context

Fetch the read-only evidence snapshot for an incident assembled from what ARES actually stored — incident, trigger alert, event timeline, nearby operational telemetry, correlation checks, and explicit availability for every evidence source (`metrics`, `incident_events`, `alerts`, `logs`, `traces`, `service_topology`, `deployment_history`, `runbooks`):

```bash
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/evidence
```

The window defaults to 300 seconds before and after the incident's `first_seen_at` and is always bounded (`before_seconds`/`after_seconds` ≤ 900, `limit` ≤ 100; invalid values are rejected rather than clamped). The response carries `evidence_format_version: 1` and an `evidence_sha256` integrity hash over a canonical serialization, so identical state and parameters always yield an identical snapshot. Phase 0.25 assembles evidence; it does not determine root cause. Logs, traces, topology, deployment history, and runbooks are reported as unavailable and are never fabricated. The endpoint reads only: it changes no incident, alert, observation, or detector state. See `docs/phase-0.25-incident-evidence-context.md`.

## Phase 0.26 read-only investigation engine

Fetch the read-only investigation report for an incident, which consumes the Phase 0.25 evidence snapshot and produces deterministic, evidence-bounded findings:

```bash
curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/investigation
```

The report describes observable patterns in error rates and latency around the alert anchor (`first_seen_at`), joint metric patterns, data sufficiency, evidence gaps, and explicit limitations. Each finding includes a stable machine-readable ID, deterministic status (`observed`, `not_observed`, `contradicted`, or `insufficient_evidence`), the rule that produced it, and references to supporting evidence. The response carries `investigation_format_version: 1` and an `investigation_sha256` integrity hash over the canonical report.

The engine fails closed: telemetry truncation makes metric/joint findings `insufficient_evidence` (no direction claimed), timeline truncation is reported separately in `data_sufficiency.timeline_truncated` without suppressing telemetry-only comparisons, and metric patterns are classified only when the Phase 0.25 correlation is effectively valid (`data_sufficiency.correlation_valid_for_investigation`) — invalid, unknown, or internally inconsistent correlation withholds all classification even when observation counts suffice (the documented no-trigger-observation-reference case remains valid). Unsupported evidence format versions (anything but `1`) are rejected before interpretation (HTTP `500` generic shape), mixed joint patterns (one metric stable, one directional) report `unknown` and are never labelled stable, and every evidence reference identifies a real observation or event. `investigation_format_version` remains `1` for the versioned Phase 0.26 contract.

Phase 0.26 reasons over evidence; it does not determine root cause or recommend remediation. Findings are candidate explanations only, not causal claims. The underlying evidence is only as truthful as stored inputs; `evidence_sha256` is an integrity identifier, not an authenticity signature. Logs, traces, topology, deployment history, and runbooks remain unavailable and are never fabricated. The endpoint reads only — it performs one coherent evidence-store read per request; after that boundary, the investigation engine is pure and makes no database, model/executor, subprocess, or network calls. It changes no incident, alert, observation, or detector state, as proven by the endpoint integration tests. See `docs/phase-0.26-read-only-investigation.md`.


## Phase 0.27 bounded remediation planning

Fetch a bounded, non-executable remediation plan for an incident:

    curl -s http://127.0.0.1:8003/api/v1/incidents/<incident_id>/remediation-plan

Phase 0.27 consumes one Phase 0.25 evidence snapshot and its Phase 0.26 investigation report. It verifies the upstream versions and investigation hash, then emits at most four manual steps: preserve evidence references, collect missing prerequisites, obtain accountable human review, and hold state changes. The current plan is blocked because logs, traces, topology, deployment history, and runbooks are not yet collected. The plan never asserts root cause, chooses a service-changing operation, generates commands, or executes anything. Every step requires human approval, and both remediation_authorized and execution_allowed are always false. See docs/phase-0.27-bounded-remediation-planning.md.

## Phase 0.28.1 controlled-execution contracts

Phase 0.28.1 adds the contract layer for a future controlled-execution capability: strict versioned contracts for source snapshots, operation intent and proposals, approvals with one reserved execution ID, attempts, independent verification, immutable terminal outcomes, reconciliation, audit events, bounded error codes, and both idempotency layers; the versioned `ARES-CANONICAL-JSON-V1` canonicalization helper with golden vectors; pure transition rules for proposal, execution, and reconciliation state; typed capability interfaces; and a registry-entry shape. It exposes no proposal, approval, cancel, run, recovery, or reconciliation endpoint, adds no persistence, SQL, migration, adapter, simulated target, dispatch, or real-world mutation capability, and keeps `REGISTERED_OPERATIONS` empty. Phase 0.25-0.27 routes, contracts, and hash semantics are unchanged, and remediation plans remain non-executable. See `docs/phase-0.28.1-contracts-and-state-invariants.md`.
