# ARES Detector Input Contract

**Status:** Implemented in Phase 0.8. The runtime payload, extraction order, feature-loss output, and autoencoder dimensions now match the frozen two-feature contract. Inference is blocked until trained weights are available.

## 1. Decision

Use **Candidate B**: the future detector receives exactly these two measured features, in this order:

1. `avg_latency_ms`
2. `error_rate_pct`

Keep `request_rate_rps` as workload context attached to the observation, not as a detector input. It can help interpret or stratify latency behavior without making traffic volume itself a fault signal. Do not use configured fault values as inputs.

## 2. Non-inputs and field roles

| Field | Role | Decision |
| --- | --- | --- |
| `request_rate_rps` | Context | Preserve as derived workload context; do not feed it to the detector in this contract. |
| `cpu_usage_pct` | Diagnostic only | Preserve its current meaning as system-wide collector-host CPU. It is not payment-service CPU or service saturation. |
| `packet_loss_pct` | Unavailable | Keep nullable in raw telemetry. Do not require it, infer it, or substitute another signal. |
| `avg_success_latency_ms` | Diagnostic / analysis only | Useful to inspect successful requests; not an additional detector input. |
| `avg_error_latency_ms` | Diagnostic / analysis only | Useful when failed requests exist; often null in normal data and not an additional detector input. |
| `fault_latency_ms`, `fault_error_rate_pct` | Experiment metadata | Preserve configured conditions separately from observed outcomes; never use them as detector features. |
| `request_count`, `window_seconds`, `error_count` | Raw telemetry | Preserve the counts and window needed to derive rates and audit observations. |

## 3. Candidate evidence

The table reports availability in the relevant local samples separately; these runs are not combined into one statistical cohort. Phase 0.3 had only 3 rows. Phase 0.5 had 30 controlled normal/degraded/recovery rows. Phase 0.6 had 24 normal-load rows, 8 at each profile.

| Candidate | Availability / missingness | Semantics and prediction-time availability | Stability and fault sensitivity | Load dependence / redundancy | Transformation consistency | Role |
| --- | --- | --- | --- | --- | --- | --- |
| `avg_latency_ms` | Present in 30/30 Phase 0.5 and 24/24 Phase 0.6 rows. | Mean elapsed time over the observed payment requests in a completed window; available when that window closes. | Phase 0.5 means: 7.760 ms normal, 524.524 ms degraded, 20.266 ms recovery. Phase 0.6 within-profile SDs were 2.561, 1.993, and 1.135 ms (low/medium/high). | Normal-load means were 15.972, 18.312, and 12.293 ms; they did not rise monotonically with request rate. Success/error split is diagnostic detail, while overall latency captures the window’s combined latency. | Fit a population z-score from explicit normal training rows and persist its mean/scale with future weights. | **Detector input** |
| `error_rate_pct` | Present in 30/30 Phase 0.5 and 24/24 Phase 0.6 rows. | `100 × observed error_count / request_count` for the same completed window. It uses observed failed HTTP/transport requests, not configured injection. | All 34 explicitly normal rows had 0% errors. All 10 controlled degraded rows had nonzero observed errors (10–60%, mean 44%); this supports a one-sided signal, not a claim about all normal service behavior. | A constant normal value does not make the feature useless: positive values distinguish the observed injected-error windows from the observed normal windows. | Apply the bounded-domain transform `error_rate_pct / 100` identically in training and serving; do not divide by fitted variance. | **Detector input** |
| `request_rate_rps` | Derivable in 24/24 Phase 0.6 rows and 30/30 Phase 0.5 rows with positive window duration. | `request_count / window_seconds`; it is measured workload, not configured target rate. It becomes available when the window closes. | Phase 0.6 means/ranges: low 4.846 (4.740–4.937), medium 8.795 (8.561–9.046), high 16.625 (16.367–17.424) requests/sec. | The profiles separate cleanly. Including the rate as a detector feature risks treating a workload change itself as anomalous. It is useful context when interpreting latency. | Use this exact formula and the same observation-window boundaries whenever context is needed. If `window_seconds <= 0`, mark the rate unavailable; do not substitute a value. | **Context, not detector input** |
| `cpu_usage_pct` | Present in 24/24 Phase 0.6 and 30/30 Phase 0.5 observations. | System-wide CPU utilization of the collector host, measured after the traffic window. It is available at observation time but does not describe the payment process. | Phase 0.6 means were 27.438%, 24.812%, and 28.337% by low/medium/high; no monotonic movement. Phase 0.5 also did not track injected degradation as a service resource measure. | Host-wide and potentially affected by unrelated local processes. It does not add trustworthy payment-service saturation information. | No service-level transformation can correct the scope mismatch. | **Diagnostic only; excluded** |
| `packet_loss_pct` | Missing/null in all 3 Phase 0.3, 30 Phase 0.5, and 24 Phase 0.6 observations. | No trustworthy flow-attributable collector-to-payment packet-loss measurement exists in the current architecture. | No stability or fault-response evidence is available. HTTP errors and timeouts do not measure packet loss. | No valid comparison can be made. | There is no measured value to transform consistently. | **Unavailable; excluded** |
| `avg_success_latency_ms` | Present in all 24 Phase 0.6 windows because all requests succeeded; null when a window has no successes. | Mean elapsed time for successful 2xx payment requests in a completed window. | In Phase 0.6 it equals `avg_latency_ms` because every request succeeded. It provides a useful diagnostic split during mixed outcomes, but no evidence requires it as a separate model input. | Overlaps overall latency when errors are absent; error rate already describes the failed-request share. | Use the same success-status rule and timing window if retained for diagnostics. | **Diagnostic / analysis only** |
| `avg_error_latency_ms` | Null in 24/24 Phase 0.6 windows because no requests failed; available in 10/30 Phase 0.5 windows. | Mean elapsed time for failed HTTP/transport requests in a completed window; null when there are none. | The available failed-request windows help explain degraded observations, but missingness under normal operation is expected. | Diagnostic split from overall latency; error rate already records whether and how often requests fail. | Use the same failure classification and timing window if retained for diagnostics. | **Diagnostic / analysis only** |

## 4. Alternatives considered

- **Candidate A (`avg_latency_ms`, `error_rate_pct`, `request_rate_rps`): rejected.** Request rate is measurable, but it is workload intensity rather than service health. The Phase 0.6 measured rates separated by design while latency was non-monotonic across those levels. Feeding rate directly risks making ordinary workload changes look anomalous. Preserve it as context for later interpretation or stratified evaluation.
- **Candidate B (`avg_latency_ms`, `error_rate_pct`, with request rate as context): selected.** Both inputs are observed service outcomes, available from the existing collector, and responded to the controlled degradation experiment. The two-input contract is smaller and avoids packet loss and mis-scoped host CPU.
- **Candidate C (add CPU, packet loss, or success/error latency): rejected.** No existing trustworthy payment-service saturation signal was found; packet loss has no measurement path; success/error latency are useful diagnostics but are not needed to express the selected outcomes.

Excluding request rate could hide workload-related changes if latency responds to load. Phase 0.6 does not show a monotonic latency increase: medium-load mean latency was higher than low, and high-load mean was lower than both. Keep measured request rate beside the detector result so later evaluation can test whether workload context is needed. Do not make it a model input solely to avoid that open question.

## 5. Existing service measurements checked

The payment target exposes `/healthz`, fault configuration, and payment handling. It has no `/metrics` endpoint or existing payment-process CPU, memory, request, connection, queue, or saturation metric. The separate base service exposes generic FastAPI/Prometheus request instrumentation and a request-latency histogram plus chaos-injection counter; that service is not the payment target and provides no trustworthy payment-service saturation signal. **Existing service-specific saturation signal: absent.** No instrumentation is added by this decision.

## 6. Training and serving rule

The implemented extraction path, which future training must reuse, is:

```text
raw completed payment observation
  ├─ avg_latency_ms  ─┐
  └─ error_rate_pct  ─┴─ validate finite values and domain → frozen model input order
  └─ request_count / window_seconds → request_rate_rps context only
```

- `avg_latency_ms` is the recorded mean elapsed request time in milliseconds for the window.
- `error_rate_pct` is derived from observed error and request counts for that same window; configured fault values are not used.
- `request_rate_rps` is exactly `request_count / window_seconds`. If `window_seconds <= 0`, mark this context unavailable. Do not invent a fallback. The two selected detector inputs can still be extracted only if their own raw values are valid.
- Missing, non-finite, or out-of-domain selected detector inputs must cause extraction/inference to fail or be marked unavailable. Do not impute from packet loss, CPU, configured faults, or another field.
- The selected feature order is `avg_latency_ms`, then `error_rate_pct`. `DetectorNormalization` applies one shared transform to training vectors and serving payloads.
- Latency uses `(avg_latency_ms - normal_mean) / normal_population_sd`. Fit both values only from explicitly labelled normal training rows. The population SD must be finite and greater than zero. Do not clip.
- Error rate uses `error_rate_pct / 100`, based on its existing `[0, 100]` domain. A constant zero normal rate maps safely to zero; positive observed rates remain positive. Do not fit a variance-based scale for this feature.
- The fitted latency mean and population SD, fixed error divisor, format version, and feature order are JSON-serializable through `to_dict()` / `from_dict()` and must be stored with future model weights. No parameter artifact is created until training.

## 7. Limitations and deferred decisions

- The autoencoder remains untrained and has no weights. The runtime refuses `/api/v1/detect` with HTTP 503 and machine-readable code `detector_not_ready`; no anomaly result is returned. No accuracy or performance claim exists.
- The local sample is small: 34 explicit normal candidate rows from Phase 0.5/0.6; it is sufficient only for an initial prototype fit, not for generalization or accuracy claims, and does not represent production behavior.
- All 34 normal rows had zero errors, while all 10 controlled degraded rows had nonzero errors. This supports retaining error rate as a one-sided signal, but rare normal error behavior remains unknown. Normal latency varied across load profiles and did not move monotonically.
- Packet loss remains unavailable; host CPU remains collector-host scope.
- Implemented now: two-feature payload and feature ordering, two-dimensional autoencoder input/output, and readiness rejection before inference. The model's existing hidden/latent architecture and threshold logic are otherwise unchanged.
- Deferred: real training, persistence/loading of fitted parameters alongside weights, threshold calibration, chronological split strategy, and backtesting. No accuracy claim exists.

Raw telemetry remains backward-compatible and retains nullable packet loss, collector-host CPU, request context derivation, success/error latency, and fault metadata. These fields are not detector inputs. No model was trained and no weights were created.

## 8. Initial prototype normalization decision

The constant zero normal error rate does not block a first prototype fit. For the available experiment, normal observations had 0% errors and all 10 fault-injected degraded observations had nonzero observed error rates. Error rate is therefore retained as a one-sided signal; this is limited controlled evidence, not proof of real-world accuracy. The 34 normal windows have varied latency and are sufficient for an initial prototype fit only. The preparation gate reports readiness for that limited purpose; it does not assert statistical representativeness.

For `avg_latency_ms`, fit the mean and population standard deviation from the selected normal candidate and transform with `(x - mean) / population_sd`. For `error_rate_pct`, divide by 100 using its schema domain. No clipping or guessed constants are used. The transformations share one implementation in `services/anomaly_service/normalization.py`; serialized parameters are designed to accompany the future weights. No model, weights, or parameter artifact were created in this phase.
