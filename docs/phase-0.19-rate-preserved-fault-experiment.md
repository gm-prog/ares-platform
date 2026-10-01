# Phase 0.19 — Rate-Preserved / Open-Loop Fault Experiment

## Why this phase exists

Phase 0.15 collected fault telemetry with a **closed-loop** generator:

```
request -> wait for response -> sleep -> request
```

With that model the client slows down whenever the service slows down, so the
offered workload is itself a function of the injected fault (observed: ~9 rps
normal vs ~1.6 rps under the latency fault). Fault effect and workload
reduction are therefore confounded, as noted in Phase 0.16/0.17.

Phase 0.19 removes that confound by offering approximately the same workload in
every condition. It is an experiment-quality gate: no detector training,
threshold, normalization, feature-contract, or alert-policy change is involved.

## Open-loop scheduling model

`scripts/run_rate_preserved_fault_campaign.py` implements a small native
asyncio scheduler (no k6/Locust/Vegeta/JMeter/Gatling):

* planned arrivals are deterministic: `start_i = window_start + i / target_rate`;
* timing uses a monotonic clock (`time.perf_counter`), injectable for tests;
* the scheduler sleeps to the next arrival deadline and dispatches a task —
  it never waits for a response before scheduling the next arrival;
* many requests may be in flight concurrently;
* at window end no new requests are created, and all in-flight requests are
  awaited and counted;
* per-request start lateness (`actual_start - planned_start`, negative noise
  clamped to zero) is recorded to prove open-loop behaviour.

## Concurrency model

Bounded concurrency via an `asyncio.Semaphore` (default **64**, configurable).
If the limit binds, the window records `concurrency_saturation_events` and the
run is reported as not rate-preserved rather than being presented as a valid
fixed-rate observation. The limit is never silently raised.

## Fixed experiment configuration

| Parameter | Value |
|---|---|
| window duration | 5 s |
| windows per phase | 8 (normal / degraded / recovery) |
| runs per profile per rate | 3 |
| offered rates | 5 / 10 / 16 rps (`low` / `medium` / `high`) |
| fault latency | 500 ms |
| fault error rate | 50 % |
| concurrency | 64 |

Matrix: 3 rates × 3 fault profiles × 3 runs = **27 source/run files**,
24 windows each = **648 windows** (216 normal, 216 degraded, 216 recovery).
The primary experimental unit is the source/run, not the window.

Fault profiles (`/api/v1/faults/configure` only):

```
latency-only : 500 ms / 0 %
error-only   :   0 ms / 50 %
combined     : 500 ms / 50 %
```

Normal is not duplicated as a separate fault profile: each source/run already
contains normal and recovery phases at the same offered rate, and Phase 0.17
provides the standalone normal-workload evidence.

## Offered vs achieved rate

Existing telemetry semantics are unchanged:

```
achieved completion rate = request_count / window_seconds
```

`window_seconds` remains the measured observation duration and is never
overwritten with the configured target. Three optional fields were added to
`TelemetryObservation` as *experiment* metadata (never detector features):

```
offered_request_rate_rps     configured request-start schedule rate
scheduler_mean_lateness_ms   mean actual_start - planned_start
scheduler_max_lateness_ms    max  actual_start - planned_start
```

All three default to `null`, so Phase 0.15/0.17/0.18 JSONL stays loadable and
the detector feature contract (`avg_latency_ms`, `error_rate_pct`) is unchanged.

Under a 500 ms fault the offered rate can stay at e.g. 16 rps while the achieved
completion rate differs — that difference is evidence, not an error.

## Quality gates

* **Scheduler gate** — mean and max start lateness must stay below 10 % of the
  inter-arrival period (20 ms @ 5 rps, 10 ms @ 10 rps, 6.25 ms @ 16 rps).
  The gate is not weakened if the host cannot hold it; the limitation is
  reported instead.
* **Concurrency gate** — no saturation events.
* **Integrity** — 8/8/8 windows per phase, one constant offered rate per
  source/run, configured fault metadata matching the profile, no malformed rows.

`scripts/analyze_phase_0_19_rate_preservation.py` classifies each source/run as
`PRESERVED`, `NOT_PRESERVED`, or `INVALID` using those rules (no fuzzy score)
and reports offered rate, achieved rates per phase, degraded/recovery deltas and
ratios versus normal, and scheduler lateness.

## Safety

Preflight verifies payment and anomaly `/healthz`, reads the fault config, and
aborts unless the service starts at 0 ms / 0 %. Faults are always reset to
0 ms / 0 % in a `finally` block and the reset is verified; a failed reset raises
`FaultResetError` and exits with a distinct status code.

## Commands

```powershell
python .\scripts\run_rate_preserved_fault_campaign.py `
    --output-dir .\data\telemetry\phase-0.19 `
    --runs-per-profile 3 --windows-per-phase 8 `
    --window-duration 5 --concurrency 64

python .\scripts\analyze_phase_0_19_rate_preservation.py `
    --input-dir .\data\telemetry\phase-0.19 `
    --report .\data\telemetry\training\phase-0.19\rate-preservation.json
```

Debug subsets (`--rates medium --profiles latency-only --runs-per-profile 1`)
are not Phase 0.19 evidence.

Raw telemetry (`data/telemetry/phase-0.19/`) and generated reports
(`data/telemetry/training/phase-0.19/`) stay Git-ignored.

## Limitations

* Open-loop fidelity is bounded by the host event loop and local network; the
  measured lateness fields are the evidence for that, per window.
* Achieved completion rate under a 500 ms fault is still affected by in-flight
  requests crossing window boundaries; only *offered* load is controlled.
* The detector is health-checked but never invoked; rows carry
  `detector_evaluated = false`.
* Three runs per profile per rate is small; descriptive comparison only, no
  causal or significance claims.
* Collection for this phase ran against the real FastAPI payment/anomaly
  services over HTTP on the host; when Docker is available, run the same
  command against `docker compose up`.

## Phase 0.19.1 — scheduler-fidelity corrective pass

The original Phase 0.19 matrix used open-loop deadline scheduling but exposed
host event-loop timing jitter: only 4/27 source/runs met the lateness gate
(observed worst max lateness ≈ 36.7 ms @ 5 rps, 18.3 ms @ 10 rps, 13.2 ms @ 16 rps).

Diagnosis: each arrival waited with a single coarse `await asyncio.sleep(delay)`
to its deadline, so OS timer granularity plus event-loop wakeup overshoot landed
directly on the request start timestamp.

Correction: `wait_until_deadline()` performs a **hybrid coarse/fine wait** —
coarse sleeping only to `deadline - fine_wait_seconds` (default 20 ms,
`--fine-wait-ms`), then cooperative `sleep(0)` yields until the monotonic
deadline. The yields keep in-flight HTTP responses progressing; there is no
blocking busy-spin and no `time.sleep` on the loop. Planned deadlines, the
open-loop model, bounded concurrency (64), telemetry semantics, and the
**unchanged** 10 % lateness gate (`SCHEDULER_LATENESS_GATE_FRACTION = 0.10`;
20 / 10 / 6.25 ms; both mean and max) all remain exactly as before.

Pilot (latency-only, 1 run per rate, 3 windows per phase, 5 s windows,
concurrency 64, `data/telemetry/phase-0.19-pilot/`, 27 real windows):

| rate | gate | worst mean lateness | worst max lateness | result |
|---|---|---|---|---|
| 5 rps | 20 ms | 0.14 ms | 1.31 ms | PASS |
| 10 rps | 10 ms | 0.10 ms | 2.15 ms | PASS |
| 16 rps | 6.25 ms | 0.08 ms | 2.34 ms | PASS |

All 27 pilot windows passed with zero concurrency saturation and zero malformed
rows; all three pilot source/runs classify as `PRESERVED`.

Limitations: the pilot is deliberately tiny (27 windows, latency-only) and does
not replace the full 27-source-run matrix, which remains a separate execution
step. The fine-wait phase trades a small amount of CPU for timing fidelity, and
fidelity still depends on host load. Pilot telemetry stays Git-ignored.

## Phase 0.19.2 — spike diagnosis and concurrency-evidence correction

The corrected full matrix (`data/telemetry/phase-0.19.1-full/`, 648 windows) gave
25/27 PRESERVED with two residual max-lateness spikes
(`medium/combined/independent-01` 16.18 ms vs 10 ms gate;
`high/error-only/independent-03` 6.26 ms vs 6.25 ms gate) while mean lateness
stayed ≈0.1 ms. Those two source-runs remain untouched evidence.

### Diagnosis (measured, not assumed)

* **No clock-source mismatch.** `loop.time()` is `time.monotonic()`, and over a
  2 s interval `perf_counter` and `loop.time()` differed by 0.0002 ms. Switching
  the scheduler to `loop.call_at()` was therefore *not* justified.
* **Event-loop stalls coincided with GC pauses (candidate mechanism).** A 5 ms-cadence loop-lag probe
  run against the two failing conditions recorded every stall above 3 ms
  (worst 12.7 ms) occurring inside a generational GC pause — 2 of 2 stalls
  matched a `gc.callbacks` pause, worst pause 12.6 ms, i.e. the same magnitude
  as the observed scheduler spikes. Stalls were rare (~1 per 12 windows), which
  is consistent with 2 failures across 27 source-runs. GC is therefore a
  *candidate mechanism associated with* the observed spikes; the experiment did
  not prove that GC caused any individual spike.
* This is **correlational evidence** about event-loop responsiveness, not proof
  of causality for any individual spike.

### Smallest justified correction

`quiesced_gc()` collects immediately **before** each measured window and
suspends automatic collection **during** it, restoring the caller's previous GC
state in a `finally` (it never force-enables GC that was already off).
The pause is moved outside the observation rather than hidden; the 5 s window
bounds accumulation, and `--no-gc-quiesce` opts out. Measured effect at the two
failing conditions: worst loop lag 12.7 ms → 2.3 ms. The open-loop model,
hybrid coarse/fine wait, fine window (20 ms), concurrency limit (64), and the
10 % gate are all unchanged.

### Diagnostics and concurrency evidence

* Opt-in `--diagnose-loop-lag` records `event_loop_lag_mean_ms` /
  `event_loop_lag_max_ms` per window (off by default).
* `concurrency_saturation_events` is now **persisted per window**, closing a real
  evidence gap: the analyzer previously could not derive `concurrency_valid`
  from telemetry and relied on a caller argument defaulting to `False`. The
  evidence policy now fails closed — all values missing: legacy dataset, caller
  hint allowed; all values present: telemetry is authoritative and any non-zero
  count gives NOT_PRESERVED; mixed present/missing: `INVALID`, since partial
  evidence must never be silently discarded.
* All three fields are optional, null-defaulting experiment metadata — never
  detector features.

### Pilot (`data/telemetry/phase-0.19.2-pilot/`, 81 windows)

3 rates × 3 profiles × 1 run × 9 windows, 5 s, concurrency 64, diagnostics on.
Both previously failing conditions (10 rps combined, 16 rps error-only) were
exercised. Result: **9/9 PRESERVED**, 0 NOT_PRESERVED, 0 INVALID; worst max
lateness 3.15 ms (5 rps, gate 20 ms) and ≤0.34 ms elsewhere; zero concurrency
saturation; 0 malformed/duplicate rows.

Limitations: loop-lag spikes up to 11.8 ms were still observed with GC quiesced,
but did not coincide with arrival deadlines in this pilot — a larger matrix may
still expose spikes. The pilot is 81 windows on Linux/uvicorn and validates
neither Windows timer behavior nor Docker Compose deployment.
