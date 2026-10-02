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

The anomaly detector listens on port `8001`; the payment target listens on port `8002`. Both provide `/healthz`. Use `/api/v1/detect` on the anomaly service and `/api/v1/pay` on the payment target.

## Development status

This is a recovered prototype baseline, not a production-ready resilience platform. The anomaly autoencoder has no trained weights, so anomaly accuracy has not been established. Its rolling threshold baseline is in-memory process-local state and resets when the service restarts. Fault injection is application-level simulation, and the React shell is not integrated with the APIs. See the service tests and individual `requirements.txt` files when developing locally.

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
