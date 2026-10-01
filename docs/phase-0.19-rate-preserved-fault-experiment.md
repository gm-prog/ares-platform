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
