# Phase 0.19.6 — Per-Event-Loop Tail Correlation Evidence

## WHAT WAS MEASURED

Phase 0.19.5 localized the rare 16 RPS scheduler tail to two different stages in two different
conditions (pre-wait return and post-wait task dispatch) and could not explain it by HTTP,
semaphore admission, or long-lived async work. Phase 0.19.6 holds the production scheduler, the
gate, the rate, the detector and payment-service semantics constant and asks one correlation
question: **is each gate breach temporally associated with a measured event-loop stall, and can
the exact stall be matched to the exact late request?**

- Code commit: `4382cc541c2de272ed2fadc201367417d9a039df`
- Harness: `scripts/test_phase_0_19_6_event_loop_correlation.py`
  (sha256 `bffc20b5365e90421a7c577c66598cfdabef953cff420d95105a0b3b1b80d0c7`, diagnostic only)
- Reused, unmodified: `wait_until_deadline`, `quiesced_gc`, `planned_start_offsets`,
  `scheduler_gate_ms`, `_probe_event_loop_lag`
- Scheduler module actually imported: `scripts/run_rate_preserved_fault_campaign.py`
  (sha256 `03208cad4b200b625e796cfc11b1c56cac68b188dc6769b37b83a40d4fbff108`)
- No production scheduler, fine wait, gate, target rate, detector, model, or payment-service change.

### Environment

- OS Linux 6.1.158+ x86_64 · Python 3.11.2 · 2 CPUs · event loop `_UnixSelectorEventLoop`
- load average at start `[0.468, 0.371, 0.273]`
- httpx 0.28.1 · uvicorn 0.54.0 · Docker: not used
- payment service: separate uvicorn process on 127.0.0.1:8002 (separate process, loopback)
- Single environment; loopback HTTP is **not** equivalent to real network conditions, and no
  cross-OS or cross-host generality is claimed.

### Configuration (predeclared, fixed before the first execution)

16 RPS · 5 s windows · 80 planned starts/window · concurrency 64 · GC quiescing ON ·
12 windows per condition · gate 6.25 ms · fine wait 20 ms · loop-lag sample period 5 ms ·
lag-event threshold 3 ms · correlation window ±10 ms · detector not evaluated.

Two conditions only, the two most informative from Phase 0.19.5:

| condition | workload | semaphore |
|---|---|---|
| S-S | synthetic trivial async task, no HTTP | 64 |
| H-E | real payment HTTP, 50% injected HTTP errors | 64 |

Conditions are **interleaved** deterministically (`S-S, H-E, H-E, S-S, …`, never more than two
consecutive slots of one condition), so neither condition is measured in one contiguous block.
The identical 24-slot block was executed **twice**, and both executions are reported in full
(execution count fixed at two before either ran; no execution, window, or outlier discarded).

### Instrumentation

Every attempt records `planned_start → wait_return → task_created_at → semaphore admission →
actual_start → request → completion`, with derived `scheduler_lateness`, `wait_overshoot`,
`task_start_delay` and `semaphore_wait` (field names mirror Phase 0.19.5 so the decomposition
stays comparable).

The reused `_probe_event_loop_lag` returns bare lag values and cannot say *when* a sample was
taken, so the loop is sampled at the same 5 ms cadence through `probe_event_loop_lag_samples`,
which records each sample's intended monotonic deadline, observed monotonic wake, lag, and wall
clock. The probe and the scheduler share one clock (`loop.time()` and `time.perf_counter()` agree
to sub-microsecond here; verified in the harness tests).

For the one breach, `nearby_lag_event` is evaluated in a predeclared ±10 ms window around the
breach instant (`actual_start`), with `True`/`False` only when the window is fully covered by
samples; uncovered windows are reported as *insufficient coverage*, never as "no lag event".
Two wider descriptive tests are also reported: overlap of the stall's unserviced interval with the
request's lateness interval, and whether an arrival instant (`planned_start`) fell inside the stall
at all.

### Harness development and execution selection

Five earlier executions of the predeclared block were run while the harness was being finalized
(before execution pooling and the stall → deadline alignment metric were complete); all five
observed 0 breaches, the largest lateness across them being 4.06 ms. They are not part of this
evidence and their raw files were replaced. No execution containing a breach was withheld or
discarded, and the two reported executions both ran the finalized harness
(`bffc20b5…`) with the same configuration.

## WHAT WAS OBSERVED

Inventory: **48 windows · 3840 attempts · 47 431 lag samples · 1 gate breach**.
Every window recorded 80/80 attempts, concurrency 64, gate 6.25 ms, zero saturation.
Pooled statuses: 2830 success, 1010 application_error (the H-E 50% injection).

### Scheduler lateness by execution and condition (ms)

| exec | cond | mean | median | p95 | p99 | max | max window lag | lag crossings | status |
|---|---|---|---|---|---|---|---|---|---|
| 1 | S-S | 0.0521 | 0.0447 | 0.0763 | 0.1618 | 1.3782 | 34.701 | 26 | 960 success |
| 1 | H-E | 0.0512 | 0.0425 | 0.0819 | 0.1785 | 0.9536 | 14.913 | 10 | 453 success / 507 error |
| 2 | S-S | 0.0509 | 0.0442 | 0.0685 | 0.1771 | 1.1879 | 15.928 | 23 | 960 success |
| 2 | H-E | 0.0631 | 0.0408 | 0.0653 | 0.1449 | **16.9632** | 14.877 | 5 | 457 success / 503 error |

### Loop-lag inventory

- 64 samples exceeded the 3 ms event threshold, in 24 of 48 windows (mean lag 0.4989 ms).
- Grouping crossings recorded within 1 ms of each other (a long stall produces consecutive
  catch-up crossings), they represent **35 distinct stall episodes**, largest **34.701 ms**
  (exec-01 S-S window 03, 7 consecutive crossings observed within 35 µs of each other).
- 0 of 35 episodes covered an arrival instant (`planned_start`): the closest approach was
  **2.533 ms**, the median gap 14.868 ms.

### The single gate breach (1 of 3840 attempts)

| field | value |
|---|---|
| execution / condition / window / slot | 2 / H-E / 10 / 19 |
| request index | 61 |
| planned start (UTC) | 2026-10-02T14:44:46.299052+00:00 |
| breach instant = actual start (UTC) | 2026-10-02T14:44:46.316015+00:00 |
| scheduler lateness | 16.9632 ms |
| wait overshoot | 16.9158 ms |
| task-start delay | 0.0469 ms |
| semaphore wait | 0.0042 ms |
| status | success |
| **dominating stage** | **before wait returns** |
| samples in ±10 ms window / lag events in it | 5 / 3 |
| coverage of the ±10 ms window | complete (fraction 1.0) |
| nearest lag event | **14.8769 ms at +0.4466 ms offset** |
| max lag within the ±10 ms window | 14.8769 ms |
| stall interval meeting the lateness interval | yes (1 episode, 3 crossings) |

All three crossings belong to one stall episode (observed at `…46.316463`, `…46.316499`,
`…46.316603`; lags 14.877, 9.915, 5.018 ms are catch-up samples of that episode). Its unserviced
interval runs from `deadline 1606.6644078` to `observed 1606.6792848`: it **began 2.533 ms after
the request's planned start** and ended **0.447 ms after the request actually started**.

### Stall episodes that met an overdue request

Exactly 1 of 35 episodes met a request lateness interval — the episode above — and the request it
met reached 16.9632 ms of lateness (the only breach). The other 34 episodes, including the largest
(34.701 ms), met no overdue request. The three crossings of the breaching episode are the only
ones in the whole experiment that met a lateness interval.

### Fault evidence

preflight `[0.0, 0.0]` → final `[0.0, 0.0]` for both executions; the H-E fault state was
configured to `0 ms / 50%` and verified before every H-E window and reset to `0 ms / 0%` and
verified after every H-E window.

### Integrity

48/48 expected windows · 3840/3840 attempts · 48/48 windows with 80/80 attempts ·
0 duplicate window keys · 0 duplicate slot keys · 0 unexpected saturation · 47 431 lag samples in
48/48 windows · 1 breach window · all executions same harness and same configuration ·
fault states clean everywhere · 0 windows discarded · 0 outliers removed · 0 detector evaluations.

## WHAT WAS INFERRED

- **The one breach had a nearby measured stall — SUPPORTED for this instance, with complete
  coverage.** The nearest lag event (14.8769 ms) was observed 0.447 ms after the breach instant,
  three threshold crossings fell inside the ±10 ms window, and the stall's unserviced interval
  overlapped the request's lateness interval. Correlation only: this is a temporal association,
  not a demonstrated cause.
- **Breaches without a nearby measured lag event — 0 of 1 in this sample.** Every breach observed
  here had a nearby stall; with a single breach this is one observation, not a rate, and it does
  not establish that breaches always have a nearby measured stall.
- **The measured stall does not fully account for the breach — CONSISTENT WITH the data.** The
  request was already 2.533 ms overdue when the stall interval began, the lateness (16.9632 ms)
  slightly exceeds the stall's own magnitude (14.8769 ms), and the probe callback was serviced
  0.447 ms *after* the request started, so the interval describes "this timer callback was not
  serviced", not "the loop was blocked". The wait-return stage carried 16.916 ms of the 16.963 ms.
- **Stage attribution is consistent with Phase 0.19.5.** The breach accumulated **before the wait
  returned**, matching the stage identified for the two S-S breaches in Phase 0.19.5.
- **Stalls are abundant and mostly misaligned with arrival deadlines — CONSISTENT WITH the data.**
  35 measured episodes of up to 34.701 ms produced no breach unless they coincided with an overdue
  request; 34 of 35 episodes met no overdue request, and none covered an arrival instant (closest
  approach 2.533 ms, median gap 14.868 ms). A stall that does not span an arrival instant cannot
  delay the open-loop deadline grid.
- The breach occurred in **H-E** (HTTP path), while the largest stall (34.701 ms) occurred in S-S
  and produced no breach; with one breach, condition-level attribution is not distinguishable from
  chance in this sample.

## WHAT WAS NOT PROVEN

No causal mechanism is established. This experiment does not prove that event-loop stalls, timer
callback delays, host scheduling, GC, or any HTTP subcomponent causes the tail. The lag probe
measures only how late *its own* periodic callback ran; a large lag is a lower bound on loop
unresponsiveness, and other ready callbacks (including the scheduler's own fine-wait yields) can
run during the interval it reports. Sampling every 5 ms cannot exclude unmeasured stalls, so a
breach without a nearby measured stall would not have disproved stall involvement. The ±10 ms
window and the 3 ms event threshold are predeclared conventions, not derived from the data. With
one breach in 3840 attempts the breach event is rare and this run is not powered to estimate the
breach↔stall association rate; the direction of the association cannot be distinguished from a
common cause. Earlier executions of the predeclared block (documented above) observed 0 breaches,
which is itself consistent with Phase 0.19.4's note that the extreme tail does not recur between
executions.

## SHA-256

```
f49c67bd94b2196f7e40f412c92c430e76f8972d036813551aff56eb714baaa6  docs/evidence/phase-0.19.6-event-loop-correlation.json
bffc20b5365e90421a7c577c66598cfdabef953cff420d95105a0b3b1b80d0c7  scripts/test_phase_0_19_6_event_loop_correlation.py
03208cad4b200b625e796cfc11b1c56cac68b188dc6769b37b83a40d4fbff108  scripts/run_rate_preserved_fault_campaign.py
```

Raw ignored telemetry, deterministic sorted path order:

```
8f01efbc98563e5e9c4eb05c6e7b54082fc8ed48f37865b5666088fbda7b108f  data/telemetry/phase-0.19.6-event-loop/exec-01/S-S/attempts-01.jsonl
9e5930e5068130903e1f2787dbd5e3deb9cd9343523c59c16a844441e98df2d5  data/telemetry/phase-0.19.6-event-loop/exec-01/S-S/lag-samples-01.jsonl
0b866b79c39130afb3f12ed814d66e1a48191379aa231cff9e81d516441f4fd6  data/telemetry/phase-0.19.6-event-loop/exec-01/S-S/run-01.jsonl
45f76481f7c6486a86c4fb6aac4c971345f46879270c063869bb355cfdc7b31b  data/telemetry/phase-0.19.6-event-loop/exec-01/H-E/attempts-01.jsonl
fe6ac01930109fb3b0e8ec9be4d48d1392869c0a5fbcb0815bb4945c9460fba1  data/telemetry/phase-0.19.6-event-loop/exec-01/H-E/lag-samples-01.jsonl
5d7169584efbb785118e2974960a9f092265e8a0e88e19f1ef1ca67962a6579d  data/telemetry/phase-0.19.6-event-loop/exec-01/H-E/run-01.jsonl
0efbd9fc2897a884f4021f87ea525898e0a6d726c005805e52a9ec2dda9d32a4  data/telemetry/phase-0.19.6-event-loop/exec-02/S-S/attempts-01.jsonl
c0c8b2676fcfd25aad91114ca19f28b3797c72392a5148194c4c663d6d6db3c4  data/telemetry/phase-0.19.6-event-loop/exec-02/S-S/lag-samples-01.jsonl
c763ae014b50565169317a999016022e0c28be1edae788b9d57f6f64aa0f6ba7  data/telemetry/phase-0.19.6-event-loop/exec-02/S-S/run-01.jsonl
ae9f0a1d9d8a576f3539eb69142f43718f0ef2030230821bcf083d896cf79423  data/telemetry/phase-0.19.6-event-loop/exec-02/H-E/attempts-01.jsonl
7f7b03c064d9be7e6920c2b4d82e6ebda1699a1e8ad58b8c391ce71118047f0a  data/telemetry/phase-0.19.6-event-loop/exec-02/H-E/lag-samples-01.jsonl
2da97c2b35b06dd250133e4236ae51ee1b668688514035f47658cddc96f451dc  data/telemetry/phase-0.19.6-event-loop/exec-02/H-E/run-01.jsonl
```
