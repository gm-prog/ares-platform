# Phase 0.16 — Empirical Telemetry Evidence Analysis

## Purpose and boundary

Phase 0.16 quantitatively describes the controlled telemetry collected by Phase 0.15 before any further detector or model decision. It reuses the shared `TelemetryObservation` schema and JSONL validation loader, plus Phase 0.15 coverage qualification. It does not change telemetry, detector behavior, or model configuration.

> Phase 0.16 is descriptive empirical evidence analysis. It does not prove detector generalization, statistical independence, production readiness, or superiority of any model.

## Analysis unit

The primary analysis unit is a source file/run. Windows are observations nested within a campaign and are secondary descriptive measurements; they are not independent experiments. Across-run profile summaries first calculate one source-local normal-to-degraded effect, then summarize those source effects. A source with more windows does not receive greater weight in the across-run summary.

A source file is the established Phase 0.13 run boundary. Separate files are distinct evaluation contexts, not proof of statistical independence. Every source is identified by its canonical path and SHA-256; the supplied path is retained as `input_path`. Observations are sorted chronologically, then by source and original line number where combined ordering is needed. Phase summaries retain source line ranges.

## Input and output

Analyze explicit files or shell-style globs:

```bash
python scripts/analyze_telemetry_evidence.py data/telemetry/phase-0.15/*.jsonl
```

```bash
python scripts/analyze_telemetry_evidence.py \
  data/telemetry/phase-0.15/combined/independent-01.jsonl \
  data/telemetry/phase-0.15/latency-only/independent-01.jsonl \
  --output-dir data/telemetry/training/phase-0.16
```

The deterministic outputs are `evidence-analysis.json` and `evidence-analysis.md` under `data/telemetry/training/phase-0.16/` by default. No generation timestamp is added. Source SHA-256 values are checked again after analysis to detect a source changing while it is read. Input telemetry is never modified.

## Metrics and comparisons

For each source and each explicitly labelled normal, degraded, and recovery phase, the report summarizes `avg_latency_ms`, observed `error_rate_pct`, and derived `request_rate_rps`. Summaries include count, minimum, maximum, mean, median, and population standard deviation. Population SD is descriptive over the measured windows in that phase; it is not a standard error or a claim about a population distribution.

The detector contract remains the ordered pair `avg_latency_ms`, `error_rate_pct`. Request rate is workload context only. `cpu_usage_pct`, `packet_loss_pct`, `avg_success_latency_ms`, `avg_error_latency_ms`, and configured fault values remain context or diagnostic fields, not detector features.

For each source containing normal and degraded rows, source-local effects report degraded-minus-normal latency and error-rate mean and median differences. Latency mean ratios are included only when the normal mean is nonzero. Error rates are compared in percentage points; no error-rate ratio is calculated. The same comparisons are reported per configured degraded fault profile.

Profiles come only from `(fault_latency_ms, fault_error_rate_pct)` metadata on degraded rows. Missing or partial metadata remains unknown; measured latency and error rate are never used to infer settings. Profile-level summaries report one source-level effect per eligible run, the number of source-runs and degraded windows, mean/median/population SD and range of those effects, and directional counts/proportions. Window totals are shown as context, not as independent sample counts.

## Recovery rule

For each detector feature, recovery is compared with that source's normal and degraded means. Profile-specific recovery is eligible only when that profile is the last degraded profile before recovery in a complete chronological sequence. The report calculates `abs(recovery_mean - normal_mean)` and `abs(recovery_mean - degraded_mean)`:

- `returned_toward_normal`: recovery is closer to the normal mean;
- `remained_degraded`: recovery is closer to the degraded mean;
- `inconclusive`: the distances tie, a required mean is unavailable, or the source does not have a chronologically complete normal → degraded → recovery sequence.

This rule uses no arbitrary tolerance. Distances and state differences are included so the classification is inspectable. It describes measured windows and is not a resilience guarantee.

## Data quality and optional telemetry

The report carries forward Phase 0.15 counts for blank lines, malformed rows, schema-invalid rows, load issues, duplicate timestamps, and exact duplicate observations. The shared loader's schema-valid rows are analyzed; malformed and invalid rows are counted and excluded by that loader. Valid duplicates are retained and can affect within-source descriptive summaries; no input is silently deduplicated. A quality flag indicates whether any counted issue may affect the descriptive analysis.

Availability is retained for `packet_loss_pct`, `cpu_usage_pct`, `avg_success_latency_ms`, and `avg_error_latency_ms`. Packet loss remains unavailable unless directly measured on the relevant network flow; HTTP errors and timeouts are not packet-loss measurements. CPU is system-wide collector-host diagnostic CPU, not payment-service CPU.

## Evidence status and limitations

The analysis consumes Phase 0.15's existing qualification result and target logic. It carries forward `INSUFFICIENT_EVIDENCE`, `PARTIAL_EVIDENCE`, or `EVALUATION_READY`. `EVALUATION_READY` means only that the predefined experiment-coverage targets are met sufficiently for a broader offline evaluation. It does not mean a model is approved, the detector is ready, or production is ready.

The report is descriptive: it performs no significance tests, causal inference, classifier fitting, threshold selection, or model comparison. Only explicit `experiment_phase` values are assigned to normal, degraded, or recovery; valid unlabelled rows remain inventoried and are not inferred into a phase. Controlled fault settings do not establish causal effects across all workloads. Small numbers of source-runs limit how broadly run-level consistency can be interpreted. Normal and degraded windows remain nested observations from their source campaign.

The frozen detector feature order remains `avg_latency_ms`, `error_rate_pct`. No model is trained or promoted, no weights are deployed, and the live anomaly detector remains not ready.
